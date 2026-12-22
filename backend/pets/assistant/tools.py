"""
Read-only tools the assistant can call.

Security model: every query here is scoped to the requesting user with the same
owner-or-shared filter the REST API uses. The model never sees data the user
couldn't fetch themselves, no matter what it is asked or what text it reads in a
pet's notes. Access control lives in this code, NOT in the prompt.

Tool inputs come from the model, so they are treated as untrusted and validated
here before use.
"""

import json
from datetime import date, timedelta

from django.db.models import Q

from pets.models import Pet, PetShare

RECORD_TYPES = ("weight", "vaccinations", "vet_visits", "all")
DEFAULT_RECORD_LIMIT = 10
MAX_RECORD_LIMIT = 50
DEFAULT_WITHIN_DAYS = 30
MAX_WITHIN_DAYS = 365


class ToolError(Exception):
    """A problem the model can recover from (bad input, unknown pet). Sent back as is_error."""


# --- Tool definitions sent to Claude -------------------------------------------------------

TOOL_DEFINITIONS = [
    {
        "name": "list_pets",
        "description": (
            "List every pet the user can see: pets they own and pets shared with them. "
            "Returns id, name, species, breed, birth date, notes and the user's access role "
            "('owner', 'editor' or 'viewer'). Call this first when you need a pet's id."
        ),
        "input_schema": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "name": "get_pet_records",
        "description": (
            "Get health records for one pet: weight history, vaccinations and/or vet visits, "
            "newest first. Weights keep their recorded unit (kg or lb) - convert before comparing."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "pet_id": {"type": "integer", "description": "The pet's id from list_pets."},
                "record_type": {
                    "type": "string",
                    "enum": list(RECORD_TYPES),
                    "description": "Which records to return. Defaults to 'all'.",
                },
                "limit": {
                    "type": "integer",
                    "description": f"Max records per type (1-{MAX_RECORD_LIMIT}). Defaults to {DEFAULT_RECORD_LIMIT}.",
                },
            },
            "required": ["pet_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "upcoming_vaccinations",
        "description": (
            "List vaccinations that are overdue or due soon, across all of the user's pets. "
            "Only the most recent dose of each vaccine counts, so a vaccine that was renewed "
            "is not reported as overdue."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "within_days": {
                    "type": "integer",
                    "description": f"Look-ahead window in days (1-{MAX_WITHIN_DAYS}). Defaults to {DEFAULT_WITHIN_DAYS}.",
                },
            },
            "additionalProperties": False,
        },
    },
]


# --- Helpers ------------------------------------------------------------------------------


def accessible_pets(user):
    """Pets the user owns or that are shared with them (same rule as PetViewSet)."""
    return Pet.objects.filter(Q(owner=user) | Q(shares__shared_with=user)).distinct()


def _role(pet, user, share_roles):
    if pet.owner_id == user.id:
        return "owner"
    return share_roles.get(pet.id, "viewer")


def _int_arg(tool_input, name, default, minimum, maximum):
    value = tool_input.get(name, default)
    # bool is a subclass of int in Python; reject it explicitly
    if isinstance(value, bool):
        raise ToolError(f"'{name}' must be an integer.")
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise ToolError(f"'{name}' must be an integer.")
    if not minimum <= value <= maximum:
        raise ToolError(f"'{name}' must be between {minimum} and {maximum}.")
    return value


def _iso(value):
    return value.isoformat() if value else None


# --- Tool implementations -----------------------------------------------------------------


def list_pets(user, tool_input, today):
    pets = list(accessible_pets(user).order_by("name"))
    share_roles = dict(
        PetShare.objects.filter(shared_with=user, pet__in=pets).values_list("pet_id", "role")
    )
    return {
        "count": len(pets),
        "pets": [
            {
                "id": pet.id,
                "name": pet.name,
                "species": pet.species,
                "breed": pet.breed,
                "birth_date": _iso(pet.birth_date),
                "notes": pet.notes,
                "your_role": _role(pet, user, share_roles),
            }
            for pet in pets
        ],
    }


def get_pet_records(user, tool_input, today):
    if "pet_id" not in tool_input:
        raise ToolError("'pet_id' is required. Use list_pets to find it.")
    pet_id = _int_arg(tool_input, "pet_id", None, 1, 2**63 - 1)
    record_type = tool_input.get("record_type", "all")
    if record_type not in RECORD_TYPES:
        raise ToolError(f"'record_type' must be one of: {', '.join(RECORD_TYPES)}.")
    limit = _int_arg(tool_input, "limit", DEFAULT_RECORD_LIMIT, 1, MAX_RECORD_LIMIT)

    pet = accessible_pets(user).filter(id=pet_id).first()
    if pet is None:
        # Same message whether the pet doesn't exist or belongs to someone else,
        # so the tool can't be used to probe for other users' pet ids.
        raise ToolError(f"No pet with id {pet_id} was found. Use list_pets to see valid ids.")

    result = {"pet": {"id": pet.id, "name": pet.name, "species": pet.species}}
    if record_type in ("weight", "all"):
        result["weight_records"] = [
            {"date": _iso(w.date), "weight": str(w.weight), "unit": w.unit, "notes": w.notes}
            for w in pet.weight_records.order_by("-date")[:limit]
        ]
    if record_type in ("vaccinations", "all"):
        result["vaccinations"] = [
            {
                "vaccine_name": v.vaccine_name,
                "date_administered": _iso(v.date_administered),
                "due_date": _iso(v.due_date),
                "veterinarian": v.veterinarian,
                "notes": v.notes,
            }
            for v in pet.vaccinations.order_by("-date_administered")[:limit]
        ]
    if record_type in ("vet_visits", "all"):
        result["vet_visits"] = [
            {
                "date": _iso(v.date),
                "reason": v.reason,
                "veterinarian": v.veterinarian,
                "cost": str(v.cost) if v.cost is not None else None,
                "notes": v.notes,
            }
            for v in pet.vet_visits.order_by("-date")[:limit]
        ]
    return result


def upcoming_vaccinations(user, tool_input, today):
    within_days = _int_arg(tool_input, "within_days", DEFAULT_WITHIN_DAYS, 1, MAX_WITHIN_DAYS)
    horizon = today + timedelta(days=within_days)

    # Keep only the latest dose per (pet, vaccine name); older doses were superseded.
    latest = {}
    for pet in accessible_pets(user).prefetch_related("vaccinations"):
        for vac in pet.vaccinations.all():
            key = (pet.id, vac.vaccine_name.strip().lower())
            current = latest.get(key)
            if current is None or vac.date_administered > current[1].date_administered:
                latest[key] = (pet, vac)

    items = []
    for pet, vac in latest.values():
        if vac.due_date is None or vac.due_date > horizon:
            continue
        days = (vac.due_date - today).days
        items.append(
            {
                "pet_id": pet.id,
                "pet_name": pet.name,
                "vaccine_name": vac.vaccine_name,
                "last_administered": _iso(vac.date_administered),
                "due_date": _iso(vac.due_date),
                "status": "overdue" if days < 0 else "due_soon",
                "days_until_due": days,
            }
        )
    items.sort(key=lambda item: item["due_date"])
    return {"today": today.isoformat(), "within_days": within_days, "vaccinations": items}


TOOL_FUNCTIONS = {
    "list_pets": list_pets,
    "get_pet_records": get_pet_records,
    "upcoming_vaccinations": upcoming_vaccinations,
}


def execute_tool(user, name, tool_input, today=None):
    """
    Run one tool for `user`. Returns (content, is_error).

    Never raises for problems the model caused (unknown tool, bad input): those come back as
    is_error=True so the model can correct itself. Unexpected exceptions propagate - a bug in
    our code should surface as a 5xx, not be fed to the model.
    """
    today = today or date.today()
    func = TOOL_FUNCTIONS.get(name)
    if func is None:
        return f"Unknown tool '{name}'. Available tools: {', '.join(TOOL_FUNCTIONS)}.", True
    if not isinstance(tool_input, dict):
        return "Tool input must be a JSON object.", True
    try:
        return json.dumps(func(user, tool_input, today)), False
    except ToolError as exc:
        return str(exc), True
