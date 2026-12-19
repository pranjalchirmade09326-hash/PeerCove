from fastapi import APIRouter, Depends
from app.core.security import get_current_user_id
from app.schemas.intake import IntakeCreate, IntakeUpdate, IntakeResponseCreate
from app.services.intake_service import IntakeService, get_intake_service
from app.services.member_service import MemberService, get_member_service

router = APIRouter(prefix="/api/v1/intakes", tags=["Intakes"])


@router.get("")
async def list_intakes(
    limit: int = 20,
    user_id: str = Depends(get_current_user_id),
    service: IntakeService = Depends(get_intake_service),
):
    return await service.list_intakes(user_id, limit=limit)


@router.post("/consent")
async def record_intake_consent(
    payload: dict,
    user_id: str = Depends(get_current_user_id),
    member_service: MemberService = Depends(get_member_service),
):
    """Spec alias for POST /api/v1/consents (Journey 1: Informed Consent Setup)."""
    return await member_service.create_consent(user_id, payload)


@router.post("")
@router.post("/sessions")
async def create_intake(
    payload: IntakeCreate,
    user_id: str = Depends(get_current_user_id),
    service: IntakeService = Depends(get_intake_service),
):
    return await service.create_intake(user_id, payload)


@router.patch("/{intake_id}")
async def update_intake(
    intake_id: str,
    payload: IntakeUpdate,
    user_id: str = Depends(get_current_user_id),
    service: IntakeService = Depends(get_intake_service),
):
    return await service.update_intake(intake_id, user_id, payload)


@router.post("/responses")
async def add_intake_response_direct(
    payload: dict,
    user_id: str = Depends(get_current_user_id),
    service: IntakeService = Depends(get_intake_service),
):
    return await service.add_response_direct(user_id, payload)


@router.get("/{intake_id}")
async def get_intake(
    intake_id: str,
    user_id: str = Depends(get_current_user_id),
    service: IntakeService = Depends(get_intake_service),
):
    return await service.get_intake(intake_id, user_id)


@router.post("/{intake_id}/responses")
async def add_intake_response(
    intake_id: str,
    payload: IntakeResponseCreate,
    user_id: str = Depends(get_current_user_id),
    service: IntakeService = Depends(get_intake_service),
):
    return await service.add_response(intake_id, payload, user_id)


@router.get("/{intake_id}/responses")
async def get_intake_responses(
    intake_id: str,
    user_id: str = Depends(get_current_user_id),
    service: IntakeService = Depends(get_intake_service),
):
    return await service.get_responses(intake_id, user_id)
