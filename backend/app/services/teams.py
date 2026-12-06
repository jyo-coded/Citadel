"""Teams: formation, leadership, problem statements and repository linking."""

from __future__ import annotations

import re
import uuid
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, Conflict, Forbidden, InvalidState, NotFound
from app.core.security import new_code
from app.core.timeutil import utcnow
from app.models import Event, ProblemStatement, Team, TeamMember, TimelineEntry, User
from app.models.enums import EventStatus, TeamStatus, TimelineKind
from app.realtime.publisher import aud_staff, aud_team, publish
from app.services import gitops, jobs
from app.services.audit import audit
from app.services.auth import profile_missing

_NAME_RE = re.compile(r"^[\w .'&+\-]{3,40}$", re.UNICODE)


def normalize_team_name(raw: str) -> tuple[str, str]:
    name = " ".join((raw or "").split())
    if not _NAME_RE.match(name):
        raise AppError("Team names are 3–40 characters: letters, numbers, spaces and . ' & + - _", code="invalid_team_name")
    return name, name.casefold()


def teams_editable(event: Event) -> bool:
    return event.status == EventStatus.REGISTRATION or (event.status == EventStatus.LIVE and not event.lock_teams_on_live)


def ps_editable(event: Event) -> bool:
    return event.status == EventStatus.REGISTRATION or (event.status == EventStatus.LIVE and not event.lock_ps_on_live)


def _require_teams_editable(event: Event) -> None:
    if not teams_editable(event):
        raise InvalidState("Teams are locked for this event. Ask an organizer if you need a change.", code="teams_locked")


async def _system_entry(session: AsyncSession, team: Team, title: str, body: str = "") -> None:
    session.add(TimelineEntry(event_id=team.event_id, team_id=team.id, author_id=None, kind=TimelineKind.SYSTEM.value, title=title[:140], body=body))


async def member_count(session: AsyncSession, team_id: uuid.UUID) -> int:
    return (await session.execute(select(func.count()).select_from(TeamMember).where(TeamMember.team_id == team_id))).scalar_one()


async def _user_team(session: AsyncSession, event_id: uuid.UUID, user_id: uuid.UUID) -> TeamMember | None:
    return (
        await session.execute(select(TeamMember).where(TeamMember.event_id == event_id, TeamMember.user_id == user_id))
    ).scalar_one_or_none()


async def create_team(session: AsyncSession, event: Event, user: User, raw_name: str) -> Team:
    _require_teams_editable(event)
    if await _user_team(session, event.id, user.id):
        raise Conflict("You are already in a team for this event. Leave it first to create a new one.", code="already_in_team")
    name, key = normalize_team_name(raw_name)
    exists = (await session.execute(select(Team.id).where(Team.event_id == event.id, Team.name_key == key))).first()
    if exists:
        raise Conflict("That team name is taken. Pick another.", code="team_name_taken")
    team = Team(event_id=event.id, name=name, name_key=key, leader_id=user.id, join_code=new_code(8))
    session.add(team)
    try:
        await session.flush()
        session.add(TeamMember(team_id=team.id, event_id=event.id, user_id=user.id, joined_at=utcnow()))
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise Conflict("That team name was just taken, or you already joined a team.", code="team_conflict") from exc
    await _system_entry(session, team, f"Team created by {user.full_name}")
    await audit(session, actor_id=user.id, event_id=event.id, action="team.create", entity_type="team", entity_id=team.id, summary=f"Created team {name}")
    await publish(session, event_id=event.id, audiences=aud_staff(event.id), type="team.created", payload={"team_id": str(team.id)})
    return team


async def join_team(session: AsyncSession, event: Event, user: User, code: str) -> Team:
    _require_teams_editable(event)
    team = (
        await session.execute(
            select(Team).where(Team.event_id == event.id, Team.join_code == code.strip().upper()).with_for_update()
        )
    ).scalar_one_or_none()
    if team is None:
        raise NotFound("No team uses that join code. Check it with your team leader.", code="invalid_join_code")
    if team.status != TeamStatus.ACTIVE:
        raise InvalidState("This team is no longer active.")
    if not team.join_enabled:
        raise InvalidState("This team is not accepting new members right now.", code="team_closed")
    current = await _user_team(session, event.id, user.id)
    if current is not None:
        if current.team_id == team.id:
            return team
        raise Conflict("You are already in another team for this event. Leave it first.", code="already_in_team")
    if await member_count(session, team.id) >= event.team_max_size:
        raise InvalidState(f"This team is full ({event.team_max_size} members).", code="team_full")
    session.add(TeamMember(team_id=team.id, event_id=event.id, user_id=user.id, joined_at=utcnow()))
    try:
        await session.flush()
    except IntegrityError as exc:
        await session.rollback()
        raise Conflict("You already joined a team.", code="already_in_team") from exc
    await _system_entry(session, team, f"{user.full_name} joined the team")
    await audit(session, actor_id=user.id, event_id=event.id, action="team.join", entity_type="team", entity_id=team.id, summary=f"{user.full_name} joined {team.name}")
    await publish(session, event_id=event.id, audiences=[aud_team(team.id), *aud_staff(event.id)], type="team.members", payload={"team_id": str(team.id)})
    return team


async def leave_team(session: AsyncSession, event: Event, user: User) -> None:
    _require_teams_editable(event)
    membership = await _user_team(session, event.id, user.id)
    if membership is None:
        raise NotFound("You are not in a team.")
    team = (await session.execute(select(Team).where(Team.id == membership.team_id).with_for_update())).scalar_one()
    count = await member_count(session, team.id)
    if team.leader_id == user.id and count > 1:
        raise InvalidState("Transfer team leadership to another member before leaving.", code="leader_must_transfer")
    await session.delete(membership)
    if count == 1:
        await session.flush()
        await audit(session, actor_id=user.id, event_id=event.id, action="team.dissolve", entity_type="team", entity_id=team.id, summary=f"Team {team.name} dissolved (last member left)")
        await session.delete(team)
    else:
        await _system_entry(session, team, f"{user.full_name} left the team")
        await audit(session, actor_id=user.id, event_id=event.id, action="team.leave", entity_type="team", entity_id=team.id, summary=f"{user.full_name} left {team.name}")
    await publish(session, event_id=event.id, audiences=[aud_team(team.id), *aud_staff(event.id)], type="team.members", payload={"team_id": str(team.id)})


async def remove_member(session: AsyncSession, event: Event, team: Team, actor: User, user_id: uuid.UUID, *, by_staff: bool = False) -> None:
    if not by_staff:
        _require_teams_editable(event)
        if team.leader_id != actor.id:
            raise Forbidden("Only the team leader can remove members.")
    if user_id == team.leader_id:
        raise InvalidState("The leader cannot be removed. Transfer leadership first.")
    membership = (
        await session.execute(select(TeamMember).where(TeamMember.team_id == team.id, TeamMember.user_id == user_id))
    ).scalar_one_or_none()
    if membership is None:
        raise NotFound("That person is not in this team.")
    removed = await session.get(User, user_id)
    await session.delete(membership)
    await _system_entry(session, team, f"{removed.full_name if removed else 'A member'} was removed from the team")
    await audit(session, actor_id=actor.id, event_id=event.id, action="team.remove_member", entity_type="team", entity_id=team.id, summary=f"Removed a member from {team.name}", data={"user_id": user_id, "by_staff": by_staff})
    await publish(session, event_id=event.id, audiences=[aud_team(team.id), *aud_staff(event.id)], type="team.members", payload={"team_id": str(team.id)})


async def transfer_leadership(session: AsyncSession, event: Event, team: Team, actor: User, user_id: uuid.UUID, *, by_staff: bool = False) -> None:
    if not by_staff and team.leader_id != actor.id:
        raise Forbidden("Only the team leader can transfer leadership.")
    membership = (
        await session.execute(select(TeamMember).where(TeamMember.team_id == team.id, TeamMember.user_id == user_id))
    ).scalar_one_or_none()
    if membership is None:
        raise NotFound("That person is not in this team.")
    team.leader_id = user_id
    new_leader = await session.get(User, user_id)
    await _system_entry(session, team, f"{new_leader.full_name if new_leader else 'A member'} is now the team leader")
    await audit(session, actor_id=actor.id, event_id=event.id, action="team.transfer", entity_type="team", entity_id=team.id, summary=f"Leadership of {team.name} transferred", data={"to": user_id})
    await publish(session, event_id=event.id, audiences=[aud_team(team.id)], type="team.updated", payload={"team_id": str(team.id)})


async def rotate_join_code(session: AsyncSession, team: Team, actor: User) -> str:
    if team.leader_id != actor.id:
        raise Forbidden("Only the team leader can change the join code.")
    team.join_code = new_code(8)
    return team.join_code


async def update_team(session: AsyncSession, event: Event, team: Team, actor: User, patch: dict[str, Any]) -> Team:
    if team.leader_id != actor.id:
        raise Forbidden("Only the team leader can change team settings.")
    if "name" in patch and patch["name"] is not None:
        _require_teams_editable(event)
        name, key = normalize_team_name(patch["name"])
        if key != team.name_key:
            taken = (await session.execute(select(Team.id).where(Team.event_id == event.id, Team.name_key == key))).first()
            if taken:
                raise Conflict("That team name is taken.", code="team_name_taken")
            team.name, team.name_key = name, key
    if "join_enabled" in patch and patch["join_enabled"] is not None:
        team.join_enabled = bool(patch["join_enabled"])
    await publish(session, event_id=event.id, audiences=[aud_team(team.id)], type="team.updated", payload={"team_id": str(team.id)})
    return team


async def problem_capacity(session: AsyncSession, event_id: uuid.UUID) -> dict[uuid.UUID, int]:
    rows = await session.execute(
        select(Team.problem_statement_id, func.count())
        .where(Team.event_id == event_id, Team.problem_statement_id.is_not(None), Team.status == TeamStatus.ACTIVE.value)
        .group_by(Team.problem_statement_id)
    )
    return {ps_id: count for ps_id, count in rows.all()}


async def choose_problem(session: AsyncSession, event: Event, team: Team, actor: User, ps_id: uuid.UUID, *, by_staff: bool = False) -> Team:
    if not by_staff:
        if team.leader_id != actor.id:
            raise Forbidden("Only the team leader can choose the problem statement.")
        if not ps_editable(event):
            raise InvalidState("Problem statements are locked for this event.", code="ps_locked")
    ps = (
        await session.execute(select(ProblemStatement).where(ProblemStatement.id == ps_id).with_for_update())
    ).scalar_one_or_none()
    if ps is None or ps.event_id != event.id or not ps.is_active:
        raise NotFound("Problem statement not found.")
    if team.problem_statement_id == ps.id:
        return team
    if ps.max_teams is not None and not by_staff:
        taken = (
            await session.execute(
                select(func.count()).select_from(Team).where(
                    Team.problem_statement_id == ps.id, Team.status == TeamStatus.ACTIVE.value
                )
            )
        ).scalar_one()
        if taken >= ps.max_teams:
            raise InvalidState(f"{ps.code} is full ({ps.max_teams} teams). Choose another problem statement.", code="ps_full")
    team.problem_statement_id = ps.id
    await _system_entry(session, team, f"Problem statement selected: {ps.code} — {ps.title}")
    await audit(session, actor_id=actor.id, event_id=event.id, action="team.choose_ps", entity_type="team", entity_id=team.id, summary=f"{team.name} chose {ps.code}", data={"by_staff": by_staff})
    await publish(session, event_id=event.id, audiences=[aud_team(team.id), *aud_staff(event.id)], type="team.updated", payload={"team_id": str(team.id)})
    return team


async def link_repo(session: AsyncSession, event: Event, team: Team, actor: User, url: str, branch: str | None, *, by_staff: bool = False) -> Team:
    if not by_staff:
        if team.leader_id != actor.id:
            raise Forbidden("Only the team leader can link the repository.")
        if event.status not in (EventStatus.REGISTRATION, EventStatus.LIVE):
            raise InvalidState("Repositories can only be linked during registration or while the event is live.")
        if event.status == EventStatus.LIVE and team.repo_url:
            raise InvalidState("The repository cannot be changed while the event is live. Ask an organizer.", code="repo_locked")
    ref = gitops.parse_repo_url(url)
    chosen_branch = gitops.validate_branch(branch) if branch else ref.branch
    clash = (
        await session.execute(
            select(Team.name).where(Team.event_id == event.id, Team.repo_full_name == ref.full_name, Team.id != team.id)
        )
    ).first()
    if clash:
        raise Conflict("Another team already linked this repository.", code="repo_taken")
    head = await gitops.ls_remote(ref, chosen_branch)
    if chosen_branch and head.sha is None and head.branch == chosen_branch:
        # Branch does not exist yet; allowed only if the repository is empty overall.
        default = await gitops.ls_remote(ref, None)
        if default.sha is not None:
            raise AppError(f"The branch '{chosen_branch}' does not exist in this repository.", code="branch_missing")
    team.repo_url = ref.web_url
    team.repo_full_name = ref.full_name
    team.repo_branch = chosen_branch or head.branch or "main"
    team.repo_linked_at = utcnow()
    team.repo_head_sha = None
    team.repo_last_error = None
    team.repo_next_poll_at = utcnow()
    await jobs.enqueue(
        session,
        "repo.sync",
        {"team_id": str(team.id), "source": "link"},
        requires=jobs.CAP_REPO,
        priority=jobs.PRIO_HIGH,
        unique_key=f"repo.sync:{team.id}",
        event_id=event.id,
    )
    await _system_entry(session, team, "Repository linked", f"{ref.web_url} (branch `{team.repo_branch}`)")
    await audit(session, actor_id=actor.id, event_id=event.id, action="team.link_repo", entity_type="team", entity_id=team.id, summary=f"{team.name} linked {ref.full_name}", data={"url": ref.web_url, "branch": team.repo_branch, "by_staff": by_staff})
    await publish(session, event_id=event.id, audiences=[aud_team(team.id), *aud_staff(event.id)], type="team.updated", payload={"team_id": str(team.id)})
    return team


async def team_members(session: AsyncSession, team_id: uuid.UUID) -> list[tuple[TeamMember, User]]:
    rows = await session.execute(
        select(TeamMember, User).join(User, User.id == TeamMember.user_id).where(TeamMember.team_id == team_id).order_by(TeamMember.joined_at)
    )
    return list(rows.tuples().all())


async def team_readiness(session: AsyncSession, event: Event, team: Team) -> dict[str, Any]:
    members = await team_members(session, team.id)
    missing: list[str] = []
    if len(members) < event.team_min_size:
        missing.append(f"At least {event.team_min_size} members (currently {len(members)})")
    incomplete = [user.full_name for _, user in members if profile_missing(user, event.required_profile_fields)]
    if incomplete:
        missing.append("Complete profiles: " + ", ".join(incomplete))
    has_ps = (await session.execute(select(func.count()).select_from(ProblemStatement).where(ProblemStatement.event_id == event.id, ProblemStatement.is_active.is_(True)))).scalar_one()
    if has_ps and team.problem_statement_id is None:
        missing.append("Choose a problem statement (team leader)")
    if not team.repo_url:
        missing.append("Link the team's GitHub repository (team leader)")
    return {"ready": not missing, "missing": missing, "member_count": len(members)}
