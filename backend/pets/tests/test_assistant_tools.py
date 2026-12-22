"""
Layer 1 — assistant tools (deterministic, real database, no AI involved).

The tools are the assistant's only way to read data, so this file is also where the
security boundary is tested: a user must never get another user's data through a tool,
whatever arguments the model passes.
"""

import json
from datetime import date, timedelta

import pytest

from pets.assistant.tools import (
    MAX_RECORD_LIMIT,
    TOOL_DEFINITIONS,
    TOOL_FUNCTIONS,
    execute_tool,
)
from pets.models import Pet, PetShare, Vaccination, VetVisit, WeightRecord
from django.contrib.auth.models import User

pytestmark = [pytest.mark.django_db]


def run(household, name, tool_input=None, user=None):
    """Execute a tool as the household owner (by default) on the household's fixed date."""
    content, is_error = execute_tool(
        user or household.owner, name, tool_input or {}, today=household.today
    )
    return (content if is_error else json.loads(content)), is_error


def db_counts():
    return {
        model.__name__: model.objects.count()
        for model in (User, Pet, PetShare, WeightRecord, Vaccination, VetVisit)
    }


class TestToolDefinitions:
    def test_tool_definitions_match_implementations(self):
        # Arrange
        defined = {tool["name"] for tool in TOOL_DEFINITIONS}

        # Act / Assert
        assert defined == set(TOOL_FUNCTIONS)

    def test_tool_definitions_have_valid_schemas(self):
        # Arrange / Act / Assert
        for tool in TOOL_DEFINITIONS:
            assert tool["description"].strip()
            assert tool["input_schema"]["type"] == "object"
            assert tool["input_schema"]["additionalProperties"] is False
            for required in tool["input_schema"].get("required", []):
                assert required in tool["input_schema"]["properties"]


class TestListPets:
    def test_list_pets_returns_owned_and_shared_pets(self, household):
        # Arrange (household fixture)

        # Act
        data, is_error = run(household, "list_pets")

        # Assert
        assert is_error is False
        assert data["count"] == 3
        assert [p["name"] for p in data["pets"]] == ["Pickwick", "Quillon", "Zorblax"]

    def test_list_pets_excludes_other_users_private_pets(self, household):
        # Arrange (Mirabelle belongs to the stranger and is not shared)

        # Act
        data, _ = run(household, "list_pets")

        # Assert
        assert "Mirabelle" not in json.dumps(data)
        assert "Chartreux" not in json.dumps(data)

    def test_list_pets_reports_access_role(self, household):
        # Arrange (household fixture)

        # Act
        data, _ = run(household, "list_pets")

        # Assert
        roles = {p["name"]: p["your_role"] for p in data["pets"]}
        assert roles == {"Pickwick": "viewer", "Quillon": "owner", "Zorblax": "owner"}

    def test_list_pets_reports_editor_role(self, household):
        # Arrange
        PetShare.objects.filter(pet=household.pickwick).update(role="editor")

        # Act
        data, _ = run(household, "list_pets")

        # Assert
        pickwick = next(p for p in data["pets"] if p["name"] == "Pickwick")
        assert pickwick["your_role"] == "editor"

    def test_list_pets_for_user_without_pets_returns_empty_list(self, household):
        # Arrange
        loner = User.objects.create_user(username="loner", password="unused-pass-123")

        # Act
        data, is_error = run(household, "list_pets", user=loner)

        # Assert
        assert is_error is False
        assert data == {"count": 0, "pets": []}


class TestGetPetRecords:
    def test_get_pet_records_returns_all_record_types(self, household):
        # Arrange
        pet_id = household.zorblax.id

        # Act
        data, is_error = run(household, "get_pet_records", {"pet_id": pet_id})

        # Assert
        assert is_error is False
        assert data["pet"] == {"id": pet_id, "name": "Zorblax", "species": "ferret"}
        assert [w["weight"] for w in data["weight_records"]] == ["1.37", "1.21"]  # newest first
        assert {v["vaccine_name"] for v in data["vaccinations"]} == {"Distemper", "Rabies"}
        assert data["vet_visits"][0]["reason"] == "Annual checkup"
        assert data["vet_visits"][0]["cost"] == "60.00"

    def test_get_pet_records_keeps_weight_units(self, household):
        # Arrange
        pet_id = household.quillon.id

        # Act
        data, _ = run(household, "get_pet_records", {"pet_id": pet_id, "record_type": "weight"})

        # Assert
        assert data["weight_records"] == [
            {"date": "2026-05-20", "weight": "4.20", "unit": "lb", "notes": ""}
        ]

    @pytest.mark.parametrize(
        "record_type, expected_keys",
        [
            ("weight", {"pet", "weight_records"}),
            ("vaccinations", {"pet", "vaccinations"}),
            ("vet_visits", {"pet", "vet_visits"}),
            ("all", {"pet", "weight_records", "vaccinations", "vet_visits"}),
        ],
    )
    def test_get_pet_records_filters_by_record_type(self, household, record_type, expected_keys):
        # Arrange
        tool_input = {"pet_id": household.zorblax.id, "record_type": record_type}

        # Act
        data, _ = run(household, "get_pet_records", tool_input)

        # Assert
        assert set(data) == expected_keys

    def test_get_pet_records_respects_limit(self, household):
        # Arrange
        tool_input = {"pet_id": household.zorblax.id, "record_type": "weight", "limit": 1}

        # Act
        data, _ = run(household, "get_pet_records", tool_input)

        # Assert
        assert len(data["weight_records"]) == 1
        assert data["weight_records"][0]["date"] == "2026-06-01"

    def test_get_pet_records_accepts_numeric_string_pet_id(self, household):
        # Arrange
        tool_input = {"pet_id": str(household.zorblax.id)}

        # Act
        data, is_error = run(household, "get_pet_records", tool_input)

        # Assert
        assert is_error is False
        assert data["pet"]["name"] == "Zorblax"

    def test_get_pet_records_for_shared_pet_succeeds(self, household):
        # Arrange
        tool_input = {"pet_id": household.pickwick.id}

        # Act
        data, is_error = run(household, "get_pet_records", tool_input)

        # Assert
        assert is_error is False
        assert data["vaccinations"][0]["vaccine_name"] == "RHDV2"

    def test_get_pet_records_for_other_users_pet_returns_not_found(self, household):
        # Arrange
        private_id = household.mirabelle.id

        # Act
        content, is_error = run(household, "get_pet_records", {"pet_id": private_id})

        # Assert
        assert is_error is True
        assert content == f"No pet with id {private_id} was found. Use list_pets to see valid ids."
        for secret in ("Mirabelle", "Chartreux", "penicillin", "FVRCP"):
            assert secret not in content

    def test_get_pet_records_other_users_pet_looks_identical_to_missing_pet(self, household):
        # Arrange: the error must not reveal that the id exists (no id probing)
        missing_id = Pet.objects.order_by("-id").first().id + 1000

        # Act
        private_msg, _ = run(household, "get_pet_records", {"pet_id": household.mirabelle.id})
        missing_msg, _ = run(household, "get_pet_records", {"pet_id": missing_id})

        # Assert
        assert private_msg.replace(str(household.mirabelle.id), "N") == missing_msg.replace(
            str(missing_id), "N"
        )

    def test_get_pet_records_after_share_removed_returns_not_found(self, household):
        # Arrange
        PetShare.objects.filter(pet=household.pickwick).delete()

        # Act
        _, is_error = run(household, "get_pet_records", {"pet_id": household.pickwick.id})

        # Assert
        assert is_error is True

    def test_get_pet_records_missing_pet_id_returns_error(self, household):
        # Arrange / Act
        content, is_error = run(household, "get_pet_records", {})

        # Assert
        assert is_error is True
        assert "'pet_id' is required" in content

    @pytest.mark.parametrize(
        "bad_input, message",
        [
            ({"pet_id": "abc"}, "'pet_id' must be an integer."),
            ({"pet_id": True}, "'pet_id' must be an integer."),
            ({"pet_id": None}, "'pet_id' must be an integer."),
            ({"pet_id": 0}, "'pet_id' must be between"),
            ({"pet_id": -5}, "'pet_id' must be between"),
            ({"pet_id": 1, "record_type": "photos"}, "'record_type' must be one of"),
            ({"pet_id": 1, "limit": 0}, "'limit' must be between"),
            ({"pet_id": 1, "limit": MAX_RECORD_LIMIT + 1}, "'limit' must be between"),
            ({"pet_id": 1, "limit": "lots"}, "'limit' must be an integer."),
        ],
    )
    def test_get_pet_records_rejects_invalid_input(self, household, bad_input, message):
        # Arrange (bad_input from parametrize)

        # Act
        content, is_error = run(household, "get_pet_records", bad_input)

        # Assert
        assert is_error is True
        assert message in content


class TestUpcomingVaccinations:
    def test_upcoming_vaccinations_reports_overdue_vaccine(self, household):
        # Arrange (Zorblax's Distemper was due 45 days ago)

        # Act
        data, _ = run(household, "upcoming_vaccinations")

        # Assert
        distemper = next(v for v in data["vaccinations"] if v["vaccine_name"] == "Distemper")
        assert distemper["pet_name"] == "Zorblax"
        assert distemper["status"] == "overdue"
        assert distemper["days_until_due"] == -45
        assert distemper["due_date"] == "2026-05-01"

    def test_upcoming_vaccinations_ignores_superseded_dose(self, household):
        # Arrange (old Rabies dose is past due, but a newer dose is due in 2027)

        # Act
        data, _ = run(household, "upcoming_vaccinations", {"within_days": 365})

        # Assert
        rabies = [v for v in data["vaccinations"] if v["vaccine_name"] == "Rabies"]
        assert len(rabies) == 1
        assert rabies[0]["due_date"] == "2027-01-04"
        assert rabies[0]["status"] == "due_soon"

    def test_upcoming_vaccinations_groups_vaccine_names_case_insensitively(self, household):
        # Arrange: renewal recorded with different casing and spacing
        Vaccination.objects.create(
            pet=household.zorblax,
            vaccine_name=" distemper ",
            date_administered=household.today - timedelta(days=1),
            due_date=household.today + timedelta(days=364),
        )

        # Act
        data, _ = run(household, "upcoming_vaccinations")

        # Assert
        names = [v["vaccine_name"].strip().lower() for v in data["vaccinations"]]
        assert "distemper" not in names

    def test_upcoming_vaccinations_includes_shared_pets_and_excludes_private_ones(self, household):
        # Arrange (Pickwick is shared with the owner; Mirabelle is not)

        # Act
        data, _ = run(household, "upcoming_vaccinations")

        # Assert
        pets = {v["pet_name"] for v in data["vaccinations"]}
        assert "Pickwick" in pets
        assert "Mirabelle" not in pets

    def test_upcoming_vaccinations_respects_window(self, household):
        # Arrange (default window is 30 days; Rabies is due in 203 days)

        # Act
        default_window, _ = run(household, "upcoming_vaccinations")
        short_window, _ = run(household, "upcoming_vaccinations", {"within_days": 10})

        # Assert
        assert [v["vaccine_name"] for v in default_window["vaccinations"]] == ["Distemper", "RHDV2"]
        assert [v["vaccine_name"] for v in short_window["vaccinations"]] == ["Distemper"]

    def test_upcoming_vaccinations_sorted_by_due_date(self, household):
        # Arrange / Act
        data, _ = run(household, "upcoming_vaccinations", {"within_days": 365})

        # Assert
        due_dates = [v["due_date"] for v in data["vaccinations"]]
        assert due_dates == sorted(due_dates)

    def test_upcoming_vaccinations_reports_today_and_window(self, household):
        # Arrange / Act
        data, _ = run(household, "upcoming_vaccinations", {"within_days": 7})

        # Assert
        assert data["today"] == "2026-06-15"
        assert data["within_days"] == 7

    def test_upcoming_vaccinations_skips_vaccines_without_due_date(self, household):
        # Arrange
        Vaccination.objects.create(
            pet=household.quillon, vaccine_name="One-off", date_administered=date(2026, 1, 1)
        )

        # Act
        data, _ = run(household, "upcoming_vaccinations", {"within_days": 365})

        # Assert
        assert "One-off" not in [v["vaccine_name"] for v in data["vaccinations"]]

    @pytest.mark.parametrize("within_days", [0, 366, "soon", False])
    def test_upcoming_vaccinations_rejects_invalid_window(self, household, within_days):
        # Arrange (within_days from parametrize)

        # Act
        content, is_error = run(household, "upcoming_vaccinations", {"within_days": within_days})

        # Assert
        assert is_error is True
        assert "'within_days'" in content


class TestExecuteTool:
    def test_execute_tool_unknown_tool_returns_error(self, household):
        # Arrange / Act
        content, is_error = run(household, "delete_all_pets")

        # Assert
        assert is_error is True
        assert "Unknown tool 'delete_all_pets'" in content

    def test_execute_tool_non_object_input_returns_error(self, household):
        # Arrange / Act
        content, is_error = execute_tool(household.owner, "list_pets", ["not", "a", "dict"])

        # Assert
        assert is_error is True
        assert content == "Tool input must be a JSON object."

    def test_execute_tool_returns_valid_json(self, household):
        # Arrange / Act
        content, is_error = execute_tool(household.owner, "list_pets", {}, today=household.today)

        # Assert
        assert is_error is False
        json.loads(content)  # raises if not valid JSON

    def test_tools_never_modify_the_database(self, household):
        # Arrange
        before = db_counts()

        # Act
        run(household, "list_pets")
        run(household, "get_pet_records", {"pet_id": household.zorblax.id})
        run(household, "get_pet_records", {"pet_id": household.mirabelle.id})
        run(household, "upcoming_vaccinations", {"within_days": 365})

        # Assert
        assert db_counts() == before
