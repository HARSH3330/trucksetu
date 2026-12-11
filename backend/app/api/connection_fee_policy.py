"""Audited local fee policy actions; no charge or refund adapter is called here."""
import uuid
from datetime import UTC,datetime
from fastapi import APIRouter,Depends,HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from app.api.auth import require_roles
from app.core.database import get_db,acquire_idempotency_lock
from app.core.routing import AuthenticationFirstRoute
from app.models import ConnectionFeeCredit
from app.services.demand_marketplace import selection_for,selection_view,audit
from app.services.connection_fee_rules import cancel_connection
from app.services.free_connections import credit_use_status,settled
from app.services.demand_schemas import ReasonInput,CancelInput

router=APIRouter(prefix='/api/v1',tags=['connection fee policy'],route_class=AuthenticationFirstRoute)
customer=require_roles('customer')


class ApplyCredit(BaseModel):
    credit_id:uuid.UUID


def credit_view(item):
    expired=item.status=='available' and item.expires_at is not None and item.expires_at<=datetime.now(UTC)
    return dict(id=str(item.id),kind=item.source_kind,status='expired' if expired else item.status,label='Platform connection fee waived',source_selection_id=str(item.source_selection_id) if item.source_selection_id else None,reserved_selection_id=str(item.reserved_selection_id) if item.reserved_selection_id else None,redeemed_selection_id=str(item.redeemed_selection_id) if item.redeemed_selection_id else None,expires_at=item.expires_at.isoformat() if item.expires_at else None,tax_treatment='confirmed',transferability='not_transferable')


def usable_view(item,use):
    """credit_view plus whether this customer may use it now (PAN verified, owner decision 2026-12-10)."""
    view=credit_view(item)
    return {**view,'usable':view['status']=='available' and bool(use['can_use_credits']),**use}


async def my_credits(db,user):
    use=await credit_use_status(db,user.id)
    items=await db.scalars(select(ConnectionFeeCredit).where(ConnectionFeeCredit.customer_id==user.id).order_by(ConnectionFeeCredit.created_at))
    return use,[usable_view(i,use) for i in items]


@router.get('/connection-credits/mine')
async def credits(db=Depends(get_db),user=Depends(customer)):
    # Stays a list for existing clients; each item also carries can_use_credits / verification_required_reason / usable.
    return (await my_credits(db,user))[1]


@router.get('/connection-credits/summary')
async def credits_summary(db=Depends(get_db),user=Depends(customer)):
    use,items=await my_credits(db,user)
    return {**use,'available_count':sum(1 for i in items if i['status']=='available'),'credits':items}


@router.post('/demand-selections/{identity}/cancel')
async def cancel(identity:uuid.UUID,payload:CancelInput,db=Depends(get_db),user=Depends(customer)):
    item,demand=await selection_for(db,identity)
    if item.customer_id!=user.id:raise HTTPException(404,"We couldn't find this booking. Refresh the page.")
    if item.contact_revealed_at and not payload.confirm_after_reveal:
        raise HTTPException(409,'You have already seen the contact details, so cancelling now gives no refund. Confirm if you still want to cancel.')
    result=await cancel_connection(db,item,demand,user.id,payload.reason)
    await db.commit()
    return result


@router.post('/admin/demand-selections/{identity}/provider-failure-credit',status_code=201)
async def confirm_failure(identity:uuid.UUID,payload:ReasonInput,db=Depends(get_db),user=Depends(require_roles('admin','superadmin'))):
    item,demand=await selection_for(db,identity)
    prior=await db.scalar(select(ConnectionFeeCredit).where(ConnectionFeeCredit.source_selection_id==item.id))
    if prior:return credit_view(prior)
    if not settled(item) or not item.contact_revealed_at:
        raise HTTPException(409,'Confirm provider failure only after a paid or credit-waived connection whose contact was revealed')
    if user.id==item.customer_id:raise HTTPException(403,'Independent administrator confirmation is required')
    credit=ConnectionFeeCredit(customer_id=item.customer_id,source_selection_id=item.id,issued_by=user.id,reason=payload.reason)
    db.add(credit);await db.flush()
    item.status='provider_failed'
    audit(db,user.id,'connection.provider_failure_confirmed','demand_selection',item.id,{'credit_id':str(credit.id),'reason':payload.reason,'refund':False,'scope':'platform_connection_fee_only'})
    await db.commit()
    return credit_view(credit)


@router.post('/demand-selections/{identity}/apply-credit')
async def apply_credit(identity:uuid.UUID,payload:ApplyCredit,db=Depends(get_db),user=Depends(customer)):
    item,demand=await selection_for(db,identity)
    if item.customer_id!=user.id:raise HTTPException(404,"We couldn't find this booking. Refresh the page.")
    if item.status!='pending' or item.order_state!='not_created' or item.gateway_order_id or item.credit_id not in {None,payload.credit_id}:
        raise HTTPException(409,'Use your credit first, then pay any balance.')
    await acquire_idempotency_lock(db,'connection-credit:'+str(user.id))
    credit=await db.scalar(select(ConnectionFeeCredit).where(ConnectionFeeCredit.id==payload.credit_id).with_for_update())
    if not credit or credit.customer_id!=user.id:raise HTTPException(404,'Credit not found')
    use=await credit_use_status(db,user.id)
    if not use['can_use_credits']:raise HTTPException(403,use['verification_required_reason'])
    if credit.source_selection_id==item.id or credit.status not in {'available','reserved'} or (credit.status=='reserved' and credit.reserved_selection_id!=item.id):
        raise HTTPException(409,'Credit is already reserved or redeemed')
    if credit.status=='available' and credit.expires_at is not None and credit.expires_at<=datetime.now(UTC):
        raise HTTPException(409,'This free connection has expired.')
    credit.status='reserved';credit.reserved_selection_id=item.id;item.credit_id=credit.id
    item.fee_snapshot={**item.fee_snapshot,'connection_fee_waived':True,'waiver_label':'Platform connection fee waived','waiver_tax_treatment':'confirmed'}
    audit(db,user.id,'connection.credit_reserved','demand_selection',item.id,{'credit_id':str(credit.id)})
    await db.commit()
    return selection_view(item)


async def redeem_captured_credit(db,item):
    if not item.credit_id:return True
    credit=await db.scalar(select(ConnectionFeeCredit).where(ConnectionFeeCredit.id==item.credit_id).with_for_update())
    if not credit or credit.status!='reserved' or credit.reserved_selection_id!=item.id:return False
    credit.status='redeemed';credit.redeemed_selection_id=item.id;credit.redeemed_at=datetime.now(UTC)
    audit(db,item.customer_id,'connection.credit_redeemed','demand_selection',item.id,{'credit_id':str(credit.id)})
    return True
