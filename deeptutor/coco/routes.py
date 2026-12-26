"""CoCo progress and points endpoints.

``router`` is mounted under ``/api/reading/coco`` with learning auth, so a
learner with the reading surface reads her own progress and points and
exchanges points for rewards. ``admin_router`` is mounted under
``/api/coco/admin`` with admin auth: the parent's view of every learner
account (wrong answers, questions asked), the reward list, and deciding
redemptions.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from dataclasses import asdict
import logging
import sqlite3
import time
from typing import Any, Literal, TypeVar

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field

from deeptutor.coco.accounts import learner_accounts, learner_databases
from deeptutor.coco.bank_pins import MAX_PINS, load_pins, pins_path, save_pins
from deeptutor.coco.daily import redemption_text
from deeptutor.coco.notify import notify_soon
from deeptutor.coco.points import points_report, redeem
from deeptutor.coco.progress import (
    LearnerDatabases,
    build_progress,
    episode_progress,
    zone_of,
)
from deeptutor.coco.store import CocoStore, InsufficientPoints, Redemption, db_path
from deeptutor.coco.think_card import NO_CARD, make_card, throttled
from deeptutor.multi_user.context import get_current_user
from deeptutor.multi_user.paths import get_admin_path_service, get_current_path_service

logger = logging.getLogger(__name__)
router = APIRouter()
admin_router = APIRouter()

Timezone = Query(default=None, max_length=64)
T = TypeVar("T")


class RedeemRequest(BaseModel):
    reward_id: str = Field(min_length=1, max_length=64)


class RewardRequest(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    cost: int


class DecisionRequest(BaseModel):
    status: Literal["fulfilled", "refunded"]


class ThinkCardRequest(BaseModel):
    text: str = Field(default="", max_length=4000)
    previous: str = Field(default="", max_length=4000)
    # One image as a data URL; 8 MB of base64 covers a phone photo.
    image: str | None = Field(default=None, max_length=8_000_000)


async def _run(work: Callable[..., T], *args: Any, **kwargs: Any) -> T:
    """Run blocking store work off the event loop and map its errors to HTTP."""
    try:
        return await asyncio.to_thread(work, *args, **kwargs)
    except InsufficientPoints as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except sqlite3.Error as exc:
        # A database busy with a write (or mid-migration): ask the page to retry.
        logger.warning("CoCo data unavailable: %s", type(exc).__name__)
        raise HTTPException(status_code=503, detail="Temporarily unavailable") from exc


def _rewards() -> CocoStore:
    """The parent's reward list lives in the admin account's CoCo database."""
    return CocoStore(db_path(get_admin_path_service()))


def _mine() -> LearnerDatabases:
    return LearnerDatabases.from_path_service(get_current_path_service())


def _learner(user_id: str) -> tuple[str, LearnerDatabases]:
    found = learner_databases(user_id)
    if found is None:
        raise HTTPException(status_code=404, detail="Learner not found")
    return found


# -- learner ----------------------------------------------------------------
@router.get("/progress")
async def my_progress(timezone: str | None = Timezone) -> dict[str, Any]:
    return await _run(build_progress, _mine(), detail=False, timezone=timezone, now=time.time())


@router.get("/episodes")
async def my_episodes() -> dict[str, Any]:
    return {"episodes": await _run(episode_progress, _mine())}


@router.get("/points")
async def my_points(timezone: str | None = Timezone) -> dict[str, Any]:
    return await _run(points_report, _mine(), _rewards(), zone_of(timezone))


@router.post("/points/redeem")
async def redeem_reward(payload: RedeemRequest, timezone: str | None = Timezone) -> dict[str, Any]:
    result = await _run(redeem, _mine(), _rewards(), payload.reward_id, zone_of(timezone))
    notify_soon(redemption_text(get_current_user().username, Redemption(**result)))
    return result


@router.post("/think-card")
async def think_card(payload: ThinkCardRequest) -> dict[str, Any]:
    """A「先想一想」prompt to show while the tutor is still thinking."""
    if throttled(get_current_user().id):
        return asdict(NO_CARD)
    card = await make_card(payload.text, payload.previous, payload.image)
    return asdict(card)


class PinsRequest(BaseModel):
    # Validated again in save_pins (positive ints); the cap bounds the body.
    pinned: list[int] = Field(max_length=MAX_PINS)


@router.get("/bank/pins")
async def my_bank_pins() -> dict[str, list[int]]:
    """Question-bank tags pinned to the tag bar, in bar order."""
    return {"pinned": await _run(load_pins, pins_path(get_current_path_service()))}


@router.put("/bank/pins")
async def save_bank_pins(payload: PinsRequest) -> dict[str, list[int]]:
    path = pins_path(get_current_path_service())
    return {"pinned": await _run(save_pins, path, list(payload.pinned))}


# -- parent -----------------------------------------------------------------
@admin_router.get("/learners")
async def learners() -> dict[str, Any]:
    rows = [{"user_id": user_id, "username": name} for user_id, name in learner_accounts()]
    return {"learners": rows}


@admin_router.get("/learners/{user_id}/progress")
async def learner_progress(user_id: str, timezone: str | None = Timezone) -> dict[str, Any]:
    username, databases = _learner(user_id)
    report = await _run(build_progress, databases, detail=True, timezone=timezone, now=time.time())
    return {"user_id": user_id, "username": username, **report}


@admin_router.get("/learners/{user_id}/points")
async def learner_points(user_id: str, timezone: str | None = Timezone) -> dict[str, Any]:
    _username, databases = _learner(user_id)
    return await _run(points_report, databases, _rewards(), zone_of(timezone))


@admin_router.post("/learners/{user_id}/redemptions/{redemption_id}")
async def decide_redemption(
    user_id: str, redemption_id: str, payload: DecisionRequest
) -> dict[str, Any]:
    _username, databases = _learner(user_id)
    store = CocoStore(databases.coco) if databases.coco else None
    if store is None:
        raise HTTPException(status_code=404, detail="Learner not found")
    return asdict(await _run(store.decide, redemption_id, payload.status))


@admin_router.get("/rewards")
async def list_rewards() -> dict[str, Any]:
    rewards = await _run(_rewards().rewards)
    return {"rewards": [asdict(reward) for reward in rewards]}


@admin_router.post("/rewards")
async def add_reward(payload: RewardRequest) -> dict[str, Any]:
    return asdict(await _run(_rewards().add_reward, payload.title, payload.cost))


@admin_router.put("/rewards/{reward_id}")
async def update_reward(reward_id: str, payload: RewardRequest) -> dict[str, Any]:
    return asdict(await _run(_rewards().update_reward, reward_id, payload.title, payload.cost))


@admin_router.delete("/rewards/{reward_id}")
async def remove_reward(reward_id: str) -> dict[str, bool]:
    await _run(_rewards().remove_reward, reward_id)
    return {"ok": True}


# -- lesson import (admin) --------------------------------------------------
from deeptutor.coco.lesson_routes import router as _lesson_router  # noqa: E402

admin_router.include_router(_lesson_router)

from deeptutor.coco.chat_practice_routes import router as _chat_practice_router  # noqa: E402

admin_router.include_router(_chat_practice_router)

from deeptutor.coco.homework_routes import admin_router as _homework_admin  # noqa: E402
from deeptutor.coco.homework_routes import learner_router as _homework_learner  # noqa: E402

router.include_router(_homework_learner)
admin_router.include_router(_homework_admin)
