from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.core.rate_limit import enforce_rate_limit
from app.services.demand_policy import public_text, reject_contact
from app.domain import ensure_chat_allowed
from app.models import Booking, BookingAllocation, Conversation, ConversationParticipant, Message, Notification, NotificationPreference, ProviderProfile, User
from app.schemas import ConversationCreate, MessageCreate, NotificationPreferenceUpdate
from app.api.auth import current_user
from app.services.notifications import EventType, notify

from app.core.routing import AuthenticationFirstRoute

router=APIRouter(route_class=AuthenticationFirstRoute, prefix="/api/v1",tags=["communications"])


async def _booking_participants(db:AsyncSession,booking:Booking)->dict[uuid.UUID,str]:
    result={booking.customer_id:"customer"}
    provider_users = await db.scalars(select(ProviderProfile.user_id).join(BookingAllocation, BookingAllocation.provider_id == ProviderProfile.id).where(BookingAllocation.booking_id==booking.id))
    for user_id in provider_users:result[user_id]="provider"
    return result


@router.get("/notifications")
async def list_notifications(unread_only:bool=False,db:AsyncSession=Depends(get_db),user:User=Depends(current_user))->dict[str,object]:
    query=select(Notification).where(Notification.user_id==user.id)
    if unread_only:query=query.where(Notification.read_at.is_(None))
    items=list(await db.scalars(query.order_by(Notification.created_at.desc()).limit(100)))
    unread=await db.scalar(select(func.count(Notification.id)).where(Notification.user_id==user.id,Notification.read_at.is_(None)))
    return {"unread_count":int(unread or 0),"items":[_notification_item(x) for x in items]}


def _notification_item(x:Notification)->dict[str,object]:
    data=x.data if isinstance(x.data,dict) else {}
    link_view=data.get("link_view")
    return {"id":str(x.id),"event_type":x.event_type,"title":public_text(x.title),"body":public_text(x.body),"read":x.read_at is not None,
            "created_at":x.created_at.isoformat(),"entity_type":x.entity_type,"entity_id":str(x.entity_id) if x.entity_id else None,
            "link_view":link_view if isinstance(link_view,str) else None}


@router.get("/notifications/unread-count")
async def unread_notification_count(request:Request,db:AsyncSession=Depends(get_db),user:User=Depends(current_user))->dict[str,object]:
    # Polled by the header bell; light per-user limit.
    await enforce_rate_limit(request,"notifications-unread",120,60,str(user.id))
    count,latest=(await db.execute(select(func.count(Notification.id),func.max(Notification.created_at)).where(Notification.user_id==user.id,Notification.read_at.is_(None)))).one()
    return {"unread_count":int(count or 0),"latest_at":latest.isoformat() if latest else None}


@router.post("/notifications/read-all")
async def mark_all_notifications_read(request:Request,db:AsyncSession=Depends(get_db),user:User=Depends(current_user))->dict[str,int]:
    await enforce_rate_limit(request,"notifications-read-all",30,60,str(user.id))
    result=await db.execute(update(Notification).where(Notification.user_id==user.id,Notification.read_at.is_(None)).values(read_at=datetime.now(UTC)).execution_options(synchronize_session=False))
    return {"updated":int(result.rowcount or 0)}


@router.post("/notifications/{notification_id}/read")
async def mark_notification_read(notification_id:uuid.UUID,db:AsyncSession=Depends(get_db),user:User=Depends(current_user))->dict[str,bool]:
    item=await db.scalar(select(Notification).where(Notification.id==notification_id,Notification.user_id==user.id).with_for_update())
    if item is None:raise HTTPException(status_code=404,detail="Notification not found")
    item.read_at=datetime.now(UTC);return {"read":True}


@router.put("/users/me/notification-preferences")
async def update_preferences(payload:NotificationPreferenceUpdate,db:AsyncSession=Depends(get_db),user:User=Depends(current_user))->dict[str,object]:
    item=await db.get(NotificationPreference,user.id)
    if item is None:item=NotificationPreference(user_id=user.id);db.add(item)
    for key,value in payload.model_dump().items():setattr(item,key,value)
    return payload.model_dump()


@router.get("/users/me/notification-preferences")
async def get_preferences(db:AsyncSession=Depends(get_db),user:User=Depends(current_user))->dict[str,object]:
    item=await db.get(NotificationPreference,user.id)
    if item is None:return NotificationPreferenceUpdate().model_dump()
    return {key:getattr(item,key) for key in NotificationPreferenceUpdate.model_fields}


@router.get("/conversations")
async def list_conversations(db:AsyncSession=Depends(get_db),user:User=Depends(current_user))->list[dict[str,object]]:
    rows=(await db.execute(
        select(Conversation,Booking.public_id,ConversationParticipant.role,ConversationParticipant.last_read_at)
        .join(ConversationParticipant,ConversationParticipant.conversation_id==Conversation.id)
        .join(Booking,Booking.id==Conversation.booking_id)
        .where(ConversationParticipant.user_id==user.id)
        .order_by(Conversation.created_at.desc())
        .limit(100)
    )).all()
    return [{"id":str(conversation.id),"booking_id":str(conversation.booking_id),"booking_public_id":public_id,
             "status":conversation.status,"role":role,"last_read_at":last_read.isoformat() if last_read else None}
            for conversation,public_id,role,last_read in rows]


@router.post("/conversations",status_code=status.HTTP_201_CREATED)
async def create_conversation(payload:ConversationCreate,db:AsyncSession=Depends(get_db),user:User=Depends(current_user))->dict[str,str]:
    booking=await db.get(Booking,payload.booking_id)
    if booking is None:raise HTTPException(status_code=404,detail="Booking not found")
    participants=await _booking_participants(db,booking)
    try:ensure_chat_allowed(booking.status,str(user.id),{str(x) for x in participants})
    except PermissionError as exc:raise HTTPException(status_code=403,detail=str(exc)) from exc
    existing=await db.scalar(select(Conversation).where(Conversation.booking_id==payload.booking_id))
    if existing:return {"id":str(existing.id),"status":existing.status}
    conversation=Conversation(booking_id=booking.id)
    db.add(conversation);await db.flush()
    db.add_all([ConversationParticipant(conversation_id=conversation.id,user_id=user_id,role=role) for user_id,role in participants.items()])
    return {"id":str(conversation.id),"status":conversation.status}


@router.get("/conversations/{conversation_id}/messages")
async def list_messages(conversation_id:uuid.UUID,db:AsyncSession=Depends(get_db),user:User=Depends(current_user))->list[dict[str,str]]:
    participant=await db.scalar(select(ConversationParticipant).where(ConversationParticipant.conversation_id==conversation_id,ConversationParticipant.user_id==user.id))
    if participant is None:raise HTTPException(status_code=403,detail="You are not part of this conversation")
    participant.last_read_at=datetime.now(UTC)
    items=list(await db.scalars(select(Message).where(Message.conversation_id==conversation_id,Message.deleted_at.is_(None)).order_by(Message.created_at).limit(500)))
    return [{"id":str(x.id),"sender_id":str(x.sender_id),"body":public_text(x.body),"created_at":x.created_at.isoformat()} for x in items]


@router.post("/conversations/{conversation_id}/messages",status_code=status.HTTP_201_CREATED)
async def send_message(conversation_id:uuid.UUID,payload:MessageCreate,db:AsyncSession=Depends(get_db),user:User=Depends(current_user))->dict[str,str]:
    reject_contact(payload.body)
    conversation=await db.get(Conversation,conversation_id)
    if conversation is None or conversation.status!="active":raise HTTPException(status_code=409,detail="Conversation is unavailable")
    booking=await db.get(Booking,conversation.booking_id);participants=await _booking_participants(db,booking) if booking else {}
    try:ensure_chat_allowed(booking.status if booking else "cancelled",str(user.id),{str(x) for x in participants})
    except PermissionError as exc:raise HTTPException(status_code=403,detail=str(exc)) from exc
    item=Message(conversation_id=conversation.id,sender_id=user.id,**payload.model_dump());db.add(item);await db.flush()
    for user_id in participants:
        if user_id!=user.id:await notify(db,user_id=user_id,event=EventType.CHAT_MESSAGE,entity_type="conversation",entity_id=conversation.id,context={"message":payload.body[:180]},dedupe_key=f"chat.message:{item.id}:{user_id}",actor_id=user.id)
    return {"id":str(item.id),"created_at":datetime.now(UTC).isoformat()}
