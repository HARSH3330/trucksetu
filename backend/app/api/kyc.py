from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload
from starlette.concurrency import run_in_threadpool

from app.api.auth import current_user, require_roles
from app.core.database import get_db
from app.models import AuditLog, KYCApplication, KYCDocument, KYCReviewEvent, ProviderProfile, User
from app.services.storage import PrivateDocumentStorage
from app.services.dependencies import get_private_document_storage

from app.core.routing import AuthenticationFirstRoute

router = APIRouter(route_class=AuthenticationFirstRoute, prefix="/api/v1/kyc", tags=["provider verification"])
DOCUMENT_TYPES = {"aadhaar", "pan", "driving_licence", "vehicle_rc", "vehicle_insurance", "fitness_certificate", "commercial_permit", "pollution_certificate", "bank_proof", "gst_certificate"}
REQUIRED = {
    "driver": {"aadhaar", "pan", "driving_licence"},
    "owner": {"aadhaar", "pan", "vehicle_rc"},
    "fleet": {"pan", "vehicle_rc", "gst_certificate"},
    "company": {"pan", "vehicle_rc", "gst_certificate"},
}
ALLOWED_BY_TYPE = {
    "driver": {"aadhaar", "pan", "driving_licence", "bank_proof"},
    "owner": {"aadhaar", "pan", "driving_licence", "vehicle_rc", "vehicle_insurance", "fitness_certificate", "commercial_permit", "pollution_certificate", "bank_proof"},
    "fleet": DOCUMENT_TYPES,
    "company": DOCUMENT_TYPES,
}

# "removed" files keep their row, private object and audit trail but leave every list, download and review.
INACTIVE = {"rejected", "removed"}


class ApplicationInput(BaseModel):
    legal_name: str = Field(min_length=2, max_length=160)
    provider_type: Literal["driver", "owner", "fleet", "company"] = "driver"
    pan_last_four: str | None = Field(default=None, pattern=r"^[A-Z0-9]{4}$")
    gstin: str | None = Field(default=None, pattern=r"^[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][A-Z0-9]Z[A-Z0-9]$")


class UploadRequest(BaseModel):
    document_type: str
    filename: str = Field(min_length=1, max_length=255)
    content_type: str


class CompleteUpload(BaseModel):
    document_type: str
    storage_key: str = Field(max_length=500)
    original_filename: str = Field(max_length=255)
    content_type: str
    expires_on: date | None = None


class ReviewInput(BaseModel):
    decision: Literal["verified", "rejected", "resubmit_required", "suspended"]
    reason: str = Field(min_length=5, max_length=2000)
    document_decisions: dict[str, Literal["accepted", "rejected"]] = Field(default_factory=dict)


class RemoveDocumentInput(BaseModel):
    reason: str = Field(min_length=10, max_length=2000)


async def require_bound_clean_scan(storage: PrivateDocumentStorage, document: KYCDocument) -> None:
    if not document.storage_version_id or document.storage_version_id == "null":
        raise HTTPException(409, "This older document needs to be uploaded again.")
    try:
        await run_in_threadpool(storage.require_clean_scan, document.storage_key, document.storage_version_id)
    except ValueError as exc:
        raise HTTPException(409, "Your file is still being scanned for safety, or it failed the scan. Wait a minute, or upload a different file.") from exc
    except Exception as exc:
        raise HTTPException(503, "Document scan could not be verified") from exc


async def own_application(user: User, db: AsyncSession) -> tuple[ProviderProfile, KYCApplication | None]:
    provider = await db.scalar(select(ProviderProfile).where(ProviderProfile.user_id == user.id))
    if not provider: raise HTTPException(404, "Provider profile not found")
    return provider, await db.scalar(select(KYCApplication).options(selectinload(KYCApplication.documents)).where(KYCApplication.provider_id == provider.id).order_by(KYCApplication.created_at.desc()))


def view(item: KYCApplication, provider: ProviderProfile | None = None) -> dict[str, object]:
    return {"id": str(item.id), "provider_id": str(item.provider_id), "provider_name": provider.display_name if provider else None,
            "provider_type": provider.provider_type if provider else None, "status": item.status,
            "legal_name": item.legal_name, "submitted_at": item.submitted_at,
            "decision_reason": item.decision_reason,
            "documents": [{"id": str(d.id), "type": d.document_type, "filename": d.original_filename,
                           "status": d.status, "expires_on": d.expires_on} for d in item.documents if d.status != "removed"]}


@router.post("/applications", status_code=status.HTTP_201_CREATED)
async def create_application(payload: ApplicationInput, user: Annotated[User, Depends(require_roles("provider", "fleet_owner", "driver"))], db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    roles = {role.role for role in user.roles}
    allowed_types = {"driver"} if "driver" in roles else {"owner", "fleet", "company"} if "fleet_owner" in roles else {"owner", "company"}
    if payload.provider_type not in allowed_types:
        raise HTTPException(403, "This verification type is not for your account type.")
    provider = await db.scalar(select(ProviderProfile).where(ProviderProfile.user_id == user.id))
    if not provider:
        provider = ProviderProfile(user_id=user.id, display_name=user.full_name, provider_type=payload.provider_type); db.add(provider); await db.flush()
    else:
        provider.provider_type = payload.provider_type
    existing = await db.scalar(select(KYCApplication).where(KYCApplication.provider_id == provider.id, KYCApplication.status.in_({"registered", "documents_submitted", "under_review", "resubmit_required"})))
    if existing: raise HTTPException(409, "You have already started verification. Continue it from the Verification page.")
    item = KYCApplication(provider_id=provider.id, legal_name=payload.legal_name, pan_last_four=payload.pan_last_four, gstin=payload.gstin); db.add(item); await db.flush()
    # Newly flushed instances do not get select-in relationship loading from a
    # SELECT. Load explicitly within an awaited operation before serialization.
    await db.refresh(item, attribute_names=["documents"])
    result = view(item, provider)
    # get_db's request-scoped teardown can run after response transmission.
    # A caller must be able to prepare uploads immediately after receiving 201.
    await db.commit()
    return result


@router.get("/applications/me")
async def my_application(user: Annotated[User, Depends(current_user)], db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    provider, item = await own_application(user, db)
    if not item: raise HTTPException(404, "Verification application not found")
    return view(item, provider)


@router.post("/uploads")
async def prepare_upload(payload: UploadRequest, user: Annotated[User, Depends(current_user)], db: AsyncSession = Depends(get_db), storage: PrivateDocumentStorage = Depends(get_private_document_storage)) -> dict[str, str | int]:
    provider, item = await own_application(user, db)
    if not item or item.status not in {"registered", "resubmit_required"}: raise HTTPException(409, "Your documents are being reviewed and can't be changed right now.")
    if payload.document_type not in ALLOWED_BY_TYPE.get(provider.provider_type, set()): raise HTTPException(422, "This document is not needed for your account type.")
    try: key, url = await run_in_threadpool(storage.upload_url, provider.id, payload.document_type, payload.filename, payload.content_type)
    except (RuntimeError, ValueError) as exc: raise HTTPException(503 if isinstance(exc, RuntimeError) else 422, str(exc)) from exc
    return {"storage_key": key, "upload_url": url, "expires_in": 600}


@router.post("/documents", status_code=status.HTTP_201_CREATED)
async def complete_upload(payload: CompleteUpload, user: Annotated[User, Depends(current_user)], db: AsyncSession = Depends(get_db), storage: PrivateDocumentStorage = Depends(get_private_document_storage)) -> dict[str, str]:
    provider, item = await own_application(user, db)
    if not item or item.status not in {"registered", "resubmit_required"}: raise HTTPException(409, "Your documents are being reviewed and can't be changed right now.")
    expected_prefix = f"kyc/{provider.id}/{payload.document_type}/"
    if payload.document_type not in ALLOWED_BY_TYPE.get(provider.provider_type, set()) or not payload.storage_key.startswith(expected_prefix): raise HTTPException(422, "Invalid document reference")
    try:
        metadata = await run_in_threadpool(storage.confirm, payload.storage_key)
        version_id = metadata.get("VersionId")
        if not isinstance(version_id, str) or not version_id or version_id == "null" or len(version_id) > 255:
            raise HTTPException(503, "Private KYC uploads require bucket versioning")
        await run_in_threadpool(storage.require_clean_scan, payload.storage_key, version_id)
        detected_type = await run_in_threadpool(storage.detected_content_type, payload.storage_key, version_id)
    except HTTPException:
        raise
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    except Exception as exc: raise HTTPException(503, "Uploaded document or malware scan could not be verified") from exc
    size = int(metadata.get("ContentLength", 0)); content_type = str(metadata.get("ContentType", payload.content_type))
    if detected_type is None or content_type != detected_type or payload.content_type != detected_type: raise HTTPException(422, "This file doesn't match its type. Upload a PDF, JPG or PNG file.")
    if size <= 0 or size > 10 * 1024 * 1024: raise HTTPException(422, "The file must be smaller than 10 MB.")
    existing = await db.scalar(select(KYCDocument.id).where(KYCDocument.application_id == item.id, KYCDocument.document_type == payload.document_type, KYCDocument.status.not_in(INACTIVE)))
    if existing: raise HTTPException(409, "You have already uploaded this document. Remove the old one before uploading a new one.")
    document = KYCDocument(application_id=item.id, document_type=payload.document_type, storage_key=payload.storage_key, storage_version_id=version_id, original_filename=payload.original_filename, content_type=content_type, size_bytes=size, expires_on=payload.expires_on); db.add(document); await db.flush()
    return {"id": str(document.id), "status": "uploaded"}


@router.post("/applications/{application_id}/submit")
async def submit(application_id: uuid.UUID, user: Annotated[User, Depends(current_user)], db: AsyncSession = Depends(get_db), storage: PrivateDocumentStorage = Depends(get_private_document_storage)) -> dict[str, object]:
    provider, item = await own_application(user, db)
    if not item or item.id != application_id or item.status not in {"registered", "resubmit_required"}: raise HTTPException(409, "Your application can't be sent yet. Check that every required document is uploaded.")
    present = {d.document_type for d in item.documents if d.status not in INACTIVE}
    missing = REQUIRED.get(provider.provider_type, REQUIRED["driver"]) - present
    if missing: raise HTTPException(422, {"message": "Required documents are missing", "missing": sorted(missing)})
    for document in item.documents:
        if document.status not in INACTIVE:
            await require_bound_clean_scan(storage, document)
    item.status = "under_review"; item.submitted_at = datetime.now(UTC); provider.kyc_status = "under_review"
    return view(item, provider)


@router.get("/admin/applications")
async def queue(filter_status: str = Query(default="under_review", alias="status"), _: User = Depends(require_roles("admin", "superadmin")), db: AsyncSession = Depends(get_db)) -> list[dict[str, object]]:
    items = list(await db.scalars(select(KYCApplication).options(selectinload(KYCApplication.documents)).where(KYCApplication.status == filter_status).order_by(KYCApplication.submitted_at)))
    providers = {provider.id: provider for provider in await db.scalars(select(ProviderProfile).where(ProviderProfile.id.in_([item.provider_id for item in items])))} if items else {}
    return [view(item, providers.get(item.provider_id)) for item in items]


@router.post("/admin/applications/{application_id}/review")
async def review(application_id: uuid.UUID, payload: ReviewInput, admin: Annotated[User, Depends(require_roles("admin", "superadmin"))], db: AsyncSession = Depends(get_db), storage: PrivateDocumentStorage = Depends(get_private_document_storage)) -> dict[str, object]:
    item = await db.scalar(select(KYCApplication).options(selectinload(KYCApplication.documents)).where(KYCApplication.id == application_id).with_for_update())
    if not item or item.status not in {"under_review", "verified", "suspended"}: raise HTTPException(409, "Application is not reviewable")
    if item.status == "suspended" and payload.decision != "resubmit_required":
        raise HTTPException(409, "Your account is suspended. Send your documents again for a new review.")
    previous = item.status
    provider = await db.get(ProviderProfile, item.provider_id)
    if not provider: raise HTTPException(404, "Provider profile not found")
    if provider.user_id == admin.id: raise HTTPException(403, "You cannot review your own verification documents")
    if payload.decision == "verified":
        required = REQUIRED.get(provider.provider_type, REQUIRED["driver"])
        documents = {document.document_type: document for document in item.documents if document.status not in INACTIVE}
        unacceptable = sorted(document_type for document_type in required if document_type not in documents or payload.document_decisions.get(document_type) != "accepted" or (documents[document_type].expires_on and documents[document_type].expires_on < date.today()))
        if unacceptable:
            raise HTTPException(422, {"message": "Required documents must be accepted and current", "documents": unacceptable})
    # Acceptance also matters during resubmit/rejection reviews, not only
    # application approval. Never accept unbound or unscanned evidence.
    for document in item.documents:
        if document.status not in INACTIVE and payload.document_decisions.get(document.document_type) == "accepted":
            await require_bound_clean_scan(storage, document)
    item.status = payload.decision; item.reviewed_at = datetime.now(UTC); item.reviewed_by = admin.id; item.decision_reason = payload.reason
    provider.kyc_status = payload.decision; provider.active = payload.decision != "suspended"
    for document in item.documents:
        if document.status not in INACTIVE and document.document_type in payload.document_decisions:
            document.status = payload.document_decisions[document.document_type]
            document.rejection_reason = payload.reason if document.status == "rejected" else None
    db.add(KYCReviewEvent(application_id=item.id, actor_id=admin.id, previous_status=previous, new_status=payload.decision, reason=payload.reason, document_decisions=payload.document_decisions))
    db.add(AuditLog(actor_id=admin.id, action="kyc.reviewed", entity_type="kyc_application", entity_id=item.id, before={"status": previous}, after={"status": payload.decision, "reason": payload.reason}))
    return view(item, provider)


@router.post("/admin/documents/{document_id}/remove")
async def remove_document(document_id: uuid.UUID, payload: RemoveDocumentInput, admin: Annotated[User, Depends(require_roles("admin", "superadmin"))], db: AsyncSession = Depends(get_db)) -> dict[str, object]:
    found = await db.get(KYCDocument, document_id)
    if not found: raise HTTPException(404, "Document not found")
    # Lock the application first so a delete and a review cannot overwrite each other.
    item = await db.scalar(select(KYCApplication).options(selectinload(KYCApplication.documents)).where(KYCApplication.id == found.application_id).with_for_update().execution_options(populate_existing=True))
    document = next((d for d in item.documents if d.id == document_id and d.status != "removed"), None) if item else None
    if not item or not document: raise HTTPException(404, "Document not found")
    provider = await db.get(ProviderProfile, item.provider_id)
    if not provider: raise HTTPException(404, "Provider profile not found")
    if provider.user_id == admin.id: raise HTTPException(403, "You cannot delete your own verification documents")
    before = {"status": document.status, "application_status": item.status}
    # Losing required evidence ends the review or approval and lets the person upload again.
    needed = document.status != "rejected" and document.document_type in REQUIRED.get(provider.provider_type, REQUIRED["driver"])
    if needed and item.status in {"under_review", "verified"}:
        db.add(KYCReviewEvent(application_id=item.id, actor_id=admin.id, previous_status=item.status, new_status="resubmit_required", reason=payload.reason, document_decisions={document.document_type: "removed"}))
        item.status = provider.kyc_status = "resubmit_required"
        item.decision_reason = payload.reason; item.reviewed_at = datetime.now(UTC); item.reviewed_by = admin.id
    document.status = "removed"
    db.add(AuditLog(actor_id=admin.id, action="kyc.document_removed", entity_type="kyc_document", entity_id=document.id, before=before, after={"status": "removed", "type": document.document_type, "reason": payload.reason, "application_status": item.status}))
    await db.commit()
    return view(item, provider)


@router.get("/documents/{document_id}/download")
async def download(document_id: uuid.UUID, user: Annotated[User, Depends(current_user)], db: AsyncSession = Depends(get_db), storage: PrivateDocumentStorage = Depends(get_private_document_storage)) -> dict[str, str | int]:
    document = await db.get(KYCDocument, document_id)
    if not document or document.status == "removed": raise HTTPException(404, "Document not found")
    item = await db.get(KYCApplication, document.application_id)
    if not item: raise HTTPException(404, "Verification application not found")
    provider = await db.get(ProviderProfile, item.provider_id)
    if not provider: raise HTTPException(404, "Provider profile not found")
    roles = {r.role for r in user.roles}
    if provider.user_id != user.id and not roles.intersection({"admin", "superadmin"}): raise HTTPException(403, "Document access denied")
    await require_bound_clean_scan(storage, document)
    try:
        url = await run_in_threadpool(storage.download_url, document.storage_key, document.storage_version_id)
    except ValueError as exc: raise HTTPException(409, str(exc)) from exc
    except RuntimeError as exc: raise HTTPException(503, str(exc)) from exc
    except Exception as exc: raise HTTPException(503, "Document scan could not be verified") from exc
    db.add(AuditLog(actor_id=user.id, action="kyc.document_downloaded", entity_type="kyc_document", entity_id=document.id, after={"owner_access": provider.user_id == user.id}))
    return {"download_url": url, "expires_in": 300}


@router.get("/admin/expiring-documents")
async def expiring_documents(days: int = Query(default=30, ge=1, le=180), _: User = Depends(require_roles("admin", "superadmin")), db: AsyncSession = Depends(get_db)) -> list[dict[str, object]]:
    cutoff = date.today() + timedelta(days=days)
    documents = list(await db.scalars(select(KYCDocument).where(KYCDocument.expires_on.is_not(None), KYCDocument.expires_on <= cutoff, KYCDocument.status != "removed").order_by(KYCDocument.expires_on)))
    return [{"id": str(d.id), "type": d.document_type, "expires_on": d.expires_on, "status": "expired" if d.expires_on and d.expires_on < date.today() else "expiring"} for d in documents]
