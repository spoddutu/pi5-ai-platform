from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Literal

NutritionSource = Literal["verified_label", "llm_estimated"]
RoleTag = Literal["acid", "fat", "binder", "aromatic", "heat", "thickener"]
MealPlanSlot = Literal["breakfast", "lunch", "dinner", "snack"]
MealPlanStatus = Literal["planned", "leftover", "skipped", "eat_out"]
ExportTemplate = Literal["compact_card", "step_guide"]
ExportChannel = Literal["lan_qr", "email", "webhook", "print_spool"]
ExportStatus = Literal["pending", "completed", "failed"]


def dumps_json(value: Any) -> str:
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


def loads_json(text: str | None, *, default: Any) -> Any:
    if text is None or text == "":
        return default
    return json.loads(text)


def loads_json_list(text: str | None) -> list[Any]:
    loaded = loads_json(text, default=[])
    if not isinstance(loaded, list):
        raise ValueError("expected JSON array")
    return loaded


@dataclass(frozen=True)
class RecipeStep:
    index: int
    text: str
    timer_minutes: int | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {"index": self.index, "text": self.text}
        if self.timer_minutes is not None:
            out["timer_minutes"] = self.timer_minutes
        return out

    @staticmethod
    def from_dict(data: dict[str, Any]) -> RecipeStep:
        return RecipeStep(
            index=int(data["index"]),
            text=str(data["text"]),
            timer_minutes=(
                int(data["timer_minutes"]) if data.get("timer_minutes") is not None else None
            ),
        )


@dataclass(frozen=True)
class NutritionEstimate:
    calories_est: float | None = None
    protein_g: float | None = None
    carbs_g: float | None = None
    fat_g: float | None = None
    fiber_g: float | None = None
    confidence: NutritionSource | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}

    @staticmethod
    def from_dict(data: dict[str, Any] | None) -> NutritionEstimate | None:
        if not data:
            return None
        conf = data.get("confidence")
        confidence: NutritionSource | None = None
        if conf in ("verified_label", "llm_estimated"):
            confidence = conf  # type: ignore[assignment]
        return NutritionEstimate(
            calories_est=_optional_float(data.get("calories_est")),
            protein_g=_optional_float(data.get("protein_g")),
            carbs_g=_optional_float(data.get("carbs_g")),
            fat_g=_optional_float(data.get("fat_g")),
            fiber_g=_optional_float(data.get("fiber_g")),
            confidence=confidence,
        )


def _optional_float(value: Any) -> float | None:
    if value is None:
        return None
    return float(value)


@dataclass(frozen=True)
class Recipe:
    id: int | None
    title: str
    base_servings: float
    cuisine: str | None = None
    category: str | None = None
    prep_minutes: int | None = None
    requires_cooking: bool = True
    equipment_tags: tuple[str, ...] = ()
    variant_of_recipe_id: int | None = None
    health_tags: tuple[str, ...] = ()
    nutrition_est: NutritionEstimate | None = None
    nutrition_source: NutritionSource | None = None
    source_creator: str | None = None
    source_url: str | None = None
    steps: tuple[RecipeStep, ...] = ()
    created_at: str | None = None
    updated_at: str | None = None

    def equipment_tags_json(self) -> str:
        return dumps_json(list(self.equipment_tags))

    def health_tags_json(self) -> str:
        return dumps_json(list(self.health_tags))

    def nutrition_est_json(self) -> str | None:
        if self.nutrition_est is None:
            return None
        return dumps_json(self.nutrition_est.to_dict())

    def steps_json(self) -> str:
        return dumps_json([step.to_dict() for step in self.steps])

    @staticmethod
    def from_row(row: Any) -> Recipe:
        steps_raw = loads_json_list(row["steps_json"])
        steps = tuple(
            RecipeStep.from_dict(item) for item in steps_raw if isinstance(item, dict)
        )
        nutrition_raw = loads_json(row["nutrition_est_json"], default=None)
        nutrition = (
            NutritionEstimate.from_dict(nutrition_raw)
            if isinstance(nutrition_raw, dict)
            else None
        )
        tags = loads_json_list(row["health_tags_json"])
        equipment_key = "equipment_tags_json"
        equipment = (
            loads_json_list(row[equipment_key])
            if equipment_key in row.keys()
            else []
        )
        return Recipe(
            id=int(row["id"]),
            title=str(row["title"]),
            base_servings=float(row["base_servings"]),
            cuisine=row["cuisine"],
            category=row["category"],
            prep_minutes=row["prep_minutes"],
            requires_cooking=bool(row["requires_cooking"]),
            equipment_tags=tuple(str(t) for t in equipment),
            variant_of_recipe_id=row["variant_of_recipe_id"],
            health_tags=tuple(str(t) for t in tags),
            nutrition_est=nutrition,
            nutrition_source=row["nutrition_source"],
            source_creator=row["source_creator"],
            source_url=row["source_url"],
            steps=steps,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
        )


@dataclass(frozen=True)
class RecipeIngredient:
    id: int | None
    recipe_id: int
    name: str
    qty_numeric: float | None = None
    unit: str | None = None
    role_tag: RoleTag | None = None
    qualitative_note: str | None = None
    is_optional: bool = False
    sort_order: int = 0

    @staticmethod
    def from_row(row: Any) -> RecipeIngredient:
        role = row["role_tag"]
        role_tag: RoleTag | None = role if role else None
        return RecipeIngredient(
            id=int(row["id"]),
            recipe_id=int(row["recipe_id"]),
            name=str(row["name"]),
            qty_numeric=row["qty_numeric"],
            unit=row["unit"],
            role_tag=role_tag,  # type: ignore[arg-type]
            qualitative_note=row["qualitative_note"],
            is_optional=bool(row["is_optional"]),
            sort_order=int(row["sort_order"]),
        )


@dataclass(frozen=True)
class ScaledIngredientLine:
    """Serialized inside favorites.scaled_ingredients_json."""

    name: str
    qty_numeric: float | None
    unit: str | None
    qualitative_note: str | None = None
    source_ingredient_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "qty_numeric": self.qty_numeric,
            "unit": self.unit,
            "qualitative_note": self.qualitative_note,
            "source_ingredient_id": self.source_ingredient_id,
        }

    @staticmethod
    def from_dict(data: dict[str, Any]) -> ScaledIngredientLine:
        qty = data.get("qty_numeric")
        return ScaledIngredientLine(
            name=str(data["name"]),
            qty_numeric=float(qty) if qty is not None else None,
            unit=data.get("unit"),
            qualitative_note=data.get("qualitative_note"),
            source_ingredient_id=data.get("source_ingredient_id"),
        )


@dataclass(frozen=True)
class AppliedSubstitution:
    """Snapshot for favorites / cook_events."""

    original_name: str
    substitute_name: str
    ratio_multiplier: float = 1.0
    prep_adjustment: str | None = None
    recipe_ingredient_id: int | None = None

    def to_dict(self) -> dict[str, Any]:
        out: dict[str, Any] = {
            "original_name": self.original_name,
            "substitute_name": self.substitute_name,
            "ratio_multiplier": self.ratio_multiplier,
        }
        if self.prep_adjustment:
            out["prep_adjustment"] = self.prep_adjustment
        if self.recipe_ingredient_id is not None:
            out["recipe_ingredient_id"] = self.recipe_ingredient_id
        return out

    @staticmethod
    def from_dict(data: dict[str, Any]) -> AppliedSubstitution:
        return AppliedSubstitution(
            original_name=str(data["original_name"]),
            substitute_name=str(data["substitute_name"]),
            ratio_multiplier=float(data.get("ratio_multiplier", 1.0)),
            prep_adjustment=data.get("prep_adjustment"),
            recipe_ingredient_id=data.get("recipe_ingredient_id"),
        )


@dataclass(frozen=True)
class CookerProfile:
    id: int | None
    display_name: str
    spice_level: str | None = None
    dietary_flags: tuple[str, ...] = ()
    daily_calorie_target_est: float | None = None
    daily_protein_target_g: float | None = None
    created_at: str | None = None

    def dietary_flags_json(self) -> str:
        return dumps_json(list(self.dietary_flags))

    @staticmethod
    def from_row(row: Any) -> CookerProfile:
        flags = loads_json_list(row["dietary_flags_json"])
        return CookerProfile(
            id=int(row["id"]),
            display_name=str(row["display_name"]),
            spice_level=row["spice_level"],
            dietary_flags=tuple(str(f) for f in flags),
            daily_calorie_target_est=row["daily_calorie_target_est"],
            daily_protein_target_g=row["daily_protein_target_g"],
            created_at=row["created_at"],
        )


@dataclass(frozen=True)
class Favorite:
    id: int | None
    recipe_id: int
    servings: float
    profile_id: int | None = None
    scaled_ingredients: tuple[ScaledIngredientLine, ...] = ()
    substitutions_applied: tuple[AppliedSubstitution, ...] = ()
    healthy_variant_recipe_id: int | None = None
    cooker_notes: str = ""
    notes: str = ""
    created_at: str | None = None

    def scaled_ingredients_json(self) -> str:
        return dumps_json([line.to_dict() for line in self.scaled_ingredients])

    def substitutions_applied_json(self) -> str:
        return dumps_json([sub.to_dict() for sub in self.substitutions_applied])

    @staticmethod
    def from_row(row: Any) -> Favorite:
        scaled = [
            ScaledIngredientLine.from_dict(item)
            for item in loads_json_list(row["scaled_ingredients_json"])
            if isinstance(item, dict)
        ]
        subs = [
            AppliedSubstitution.from_dict(item)
            for item in loads_json_list(row["substitutions_applied_json"])
            if isinstance(item, dict)
        ]
        return Favorite(
            id=int(row["id"]),
            recipe_id=int(row["recipe_id"]),
            servings=float(row["servings"]),
            profile_id=row["profile_id"],
            scaled_ingredients=tuple(scaled),
            substitutions_applied=tuple(subs),
            healthy_variant_recipe_id=row["healthy_variant_recipe_id"],
            cooker_notes=str(row["cooker_notes"] or ""),
            notes=str(row["notes"] or ""),
            created_at=row["created_at"],
        )


@dataclass(frozen=True)
class MealPlanDay:
    id: int | None
    day_index: int
    slot: MealPlanSlot
    status: MealPlanStatus = "planned"
    recipe_id: int | None = None
    servings: float | None = None
    profile_id: int | None = None
    healthy_only: bool = False

    @staticmethod
    def from_row(row: Any) -> MealPlanDay:
        return MealPlanDay(
            id=int(row["id"]),
            day_index=int(row["day_index"]),
            slot=row["slot"],  # type: ignore[arg-type]
            status=row["status"],  # type: ignore[arg-type]
            recipe_id=row["recipe_id"],
            servings=row["servings"],
            profile_id=row["profile_id"],
            healthy_only=bool(row["healthy_only"]),
        )


@dataclass(frozen=True)
class CookEvent:
    id: int | None
    recipe_id: int
    completed: bool = False
    profile_id: int | None = None
    servings: float | None = None
    rating: int | None = None
    substitutions: tuple[AppliedSubstitution, ...] = ()
    cooked_at: str | None = None

    def substitutions_json(self) -> str:
        return dumps_json([sub.to_dict() for sub in self.substitutions])

    @staticmethod
    def from_row(row: Any) -> CookEvent:
        subs = [
            AppliedSubstitution.from_dict(item)
            for item in loads_json_list(row["substitutions_json"])
            if isinstance(item, dict)
        ]
        return CookEvent(
            id=int(row["id"]),
            recipe_id=int(row["recipe_id"]),
            completed=bool(row["completed"]),
            profile_id=row["profile_id"],
            servings=row["servings"],
            rating=row["rating"],
            substitutions=tuple(subs),
            cooked_at=row["cooked_at"],
        )


@dataclass(frozen=True)
class RecipeExport:
    id: int | None
    recipe_id: int
    servings: float
    template: ExportTemplate
    channel: ExportChannel
    file_hash: str
    status: ExportStatus
    exported_at: str | None = None

    @staticmethod
    def from_row(row: Any) -> RecipeExport:
        return RecipeExport(
            id=int(row["id"]),
            recipe_id=int(row["recipe_id"]),
            servings=float(row["servings"]),
            template=row["template"],  # type: ignore[arg-type]
            channel=row["channel"],  # type: ignore[arg-type]
            file_hash=str(row["file_hash"]),
            status=row["status"],  # type: ignore[arg-type]
            exported_at=row["exported_at"],
        )


@dataclass(frozen=True)
class SubstitutionProposal:
    id: int | None
    recipe_id: int
    missing_ingredient_name: str
    substitute_name: str
    ratio_multiplier: float = 1.0
    recipe_ingredient_id: int | None = None
    role_tag: RoleTag | None = None
    prep_adjustment: str | None = None
    impact_summary: str | None = None
    rank_score: int = 0
    created_at: str | None = None

    @staticmethod
    def from_row(row: Any) -> SubstitutionProposal:
        role = row["role_tag"]
        return SubstitutionProposal(
            id=int(row["id"]),
            recipe_id=int(row["recipe_id"]),
            missing_ingredient_name=str(row["missing_ingredient_name"]),
            substitute_name=str(row["substitute_name"]),
            ratio_multiplier=float(row["ratio_multiplier"]),
            recipe_ingredient_id=row["recipe_ingredient_id"],
            role_tag=role if role else None,  # type: ignore[arg-type]
            prep_adjustment=row["prep_adjustment"],
            impact_summary=row["impact_summary"],
            rank_score=int(row["rank_score"]),
            created_at=row["created_at"],
        )


@dataclass(frozen=True)
class SubstitutionApplication:
    id: int | None
    recipe_id: int
    substitute_name: str
    ratio_multiplier: float = 1.0
    proposal_id: int | None = None
    recipe_ingredient_id: int | None = None
    prep_adjustment: str | None = None
    favorite_id: int | None = None
    applied_at: str | None = None

    @staticmethod
    def from_row(row: Any) -> SubstitutionApplication:
        return SubstitutionApplication(
            id=int(row["id"]),
            recipe_id=int(row["recipe_id"]),
            substitute_name=str(row["substitute_name"]),
            ratio_multiplier=float(row["ratio_multiplier"]),
            proposal_id=row["proposal_id"],
            recipe_ingredient_id=row["recipe_ingredient_id"],
            prep_adjustment=row["prep_adjustment"],
            favorite_id=row["favorite_id"],
            applied_at=row["applied_at"],
        )


@dataclass(frozen=True)
class ImpactSummary:
    flavor: str | None = None
    texture: str | None = None
    calorie_delta: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in self.__dict__.items() if v is not None}

    @staticmethod
    def from_json(text: str | None) -> ImpactSummary | None:
        if not text:
            return None
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            return ImpactSummary(flavor=text)
        if isinstance(data, dict):
            return ImpactSummary(
                flavor=data.get("flavor"),
                texture=data.get("texture"),
                calorie_delta=data.get("calorie_delta"),
            )
        return ImpactSummary(flavor=str(data))