from __future__ import annotations

import sqlite3
import tempfile
import time
from pathlib import Path

import pytest

from cooking_assistant.config import IngestionConfig
from cooking_assistant.db.migrate import connect, migrate
from cooking_assistant.ingestion.fetch import (
    DenyAllRobots,
    FixedResponseFetch,
    HttpFetchResponse,
    RateLimiter,
    RequestsHttpFetch,
)
from cooking_assistant.ingestion.importer import RecipeImporter
from cooking_assistant.ingestion.persist import load_persisted_recipe
from cooking_assistant.ingestion.ports import (
    YouTubeChapter,
    YouTubeTranscriptPayload,
    YouTubeTranscriptSegment,
)
from cooking_assistant.ingestion.types import RawIngredientLine, RawRecipeDraft
from cooking_assistant.ingestion.youtube import FixtureYouTubeTranscriptPort
from cooking_assistant.recipe_repository import fetch_recipe_ingredients

_FIXTURES = Path(__file__).resolve().parent / "fixtures" / "ingestion"
_BLOG_URL = "https://hebbarskitchen.com/tomato-pappu-recipe/"
_PLAIN_URL = "https://example.com/no-jsonld"
_YT_URL = "https://www.youtube.com/watch?v=vismai123abc"


class MockStructuredExtractor:
    def extract(self, html: str, *, source_url: str) -> RawRecipeDraft | None:
        if "Mystery Curry" not in html:
            return None
        return RawRecipeDraft(
            title="Mystery Curry",
            base_servings=2.0,
            prep_minutes=20,
            ingredients=[
                RawIngredientLine(name="coconut milk", qty_numeric=1.0, unit="cup"),
            ],
            steps=["Simmer until thick."],
            source_url=source_url,
            source_creator="Hebbar's Kitchen",
            nutrition_source="llm_estimated",
        )


@pytest.fixture
def ingestion_db() -> sqlite3.Connection:
    with tempfile.TemporaryDirectory() as tmp:
        db_path = Path(tmp) / "ingestion.sqlite"
        migrate(db_path=db_path)
        conn = connect(db_path)
        conn.executescript(
            """
            DELETE FROM recipe_ingredients;
            DELETE FROM recipes;
            """
        )
        conn.commit()
        yield conn
        conn.close()


def _json_ld_fixture_fetch() -> FixedResponseFetch:
    html = (_FIXTURES / "recipe_jsonld.html").read_text(encoding="utf-8")
    return FixedResponseFetch(
        {_BLOG_URL: HttpFetchResponse(url=_BLOG_URL, status_code=200, body=html)}
    )


def test_json_ld_import_success(ingestion_db: sqlite3.Connection) -> None:
    importer = RecipeImporter(
        ingestion_db,
        config=IngestionConfig(respect_robots_txt=False),
        http_fetch=_json_ld_fixture_fetch(),
        robots=DenyAllRobots(),
    )
    result = importer.import_from_url(_BLOG_URL)
    assert result.status == "success"
    assert result.tier_used == "json_ld"
    assert result.recipe_id is not None
    assert result.source_creator == "Hebbar's Kitchen"

    recipe, ingredients = load_persisted_recipe(ingestion_db, result.recipe_id)
    assert recipe.title == "Tomato Pappu"
    assert recipe.base_servings == 4.0
    assert recipe.prep_minutes == 15
    assert recipe.nutrition_source == "verified_label"
    assert len(recipe.steps) == 2
    assert len(ingredients) == 3
    names = [i.name for i in ingredients]
    assert "toor dal" in names


def test_json_ld_miss_uses_mock_extractor(ingestion_db: sqlite3.Connection) -> None:
    html = (_FIXTURES / "recipe_no_jsonld.html").read_text(encoding="utf-8")
    fetch = FixedResponseFetch(
        {_PLAIN_URL: HttpFetchResponse(url=_PLAIN_URL, status_code=200, body=html)}
    )
    importer = RecipeImporter(
        ingestion_db,
        config=IngestionConfig(respect_robots_txt=False),
        http_fetch=fetch,
        extractor=MockStructuredExtractor(),
    )
    result = importer.import_from_url(_PLAIN_URL)
    assert result.status == "success"
    assert result.tier_used == "structured_extract"
    recipe, ingredients = load_persisted_recipe(ingestion_db, result.recipe_id)
    assert recipe.title == "Mystery Curry"
    assert ingredients[0].name == "coconut milk"


def test_youtube_fixture_normalization(ingestion_db: sqlite3.Connection) -> None:
    payload = YouTubeTranscriptPayload(
        video_id="vismai123abc",
        title="Gutti Vankaya Curry",
        channel_name="Vismai Food Official",
        segments=(
            YouTubeTranscriptSegment(text="Add 1 cup peanuts", start_seconds=10.0),
            YouTubeTranscriptSegment(text="Roast until golden.", start_seconds=40.0),
        ),
        chapters=(
            YouTubeChapter(title="Prep stuffed brinjals", start_seconds=0.0),
            YouTubeChapter(title="Simmer curry base", start_seconds=120.0),
        ),
    )
    yt_port = FixtureYouTubeTranscriptPort({"vismai123abc": payload})
    importer = RecipeImporter(
        ingestion_db,
        youtube=yt_port,
    )
    result = importer.import_from_url(_YT_URL)
    assert result.status == "success"
    assert result.tier_used == "youtube_transcript"
    assert result.source_creator == "Vismai Food"
    recipe, _ = load_persisted_recipe(ingestion_db, result.recipe_id)
    assert recipe.title == "Gutti Vankaya Curry"
    assert [s.text for s in recipe.steps] == [
        "Prep stuffed brinjals",
        "Simmer curry base",
    ]


def test_manual_text_import(ingestion_db: sqlite3.Connection) -> None:
    text = """title: Instant Cucumber Salad
servings: 2
prep minutes: 5
ingredients:
- 1 cucumber, sliced
- 1 tbsp lemon juice
steps:
1. Toss cucumber with lemon juice.
2. Serve chilled.
"""
    importer = RecipeImporter(ingestion_db)
    result = importer.import_from_text(
        text,
        source_url="manual://cucumber-salad",
        source_creator="Amma Cheti Vanta",
    )
    assert result.status == "success"
    assert result.tier_used == "manual"
    recipe, ingredients = load_persisted_recipe(ingestion_db, result.recipe_id)
    assert recipe.title == "Instant Cucumber Salad"
    assert recipe.requires_cooking is False
    assert ingredients[0].qty_numeric == 1.0


def test_robots_disallow_blocks_fetch(ingestion_db: sqlite3.Connection) -> None:
    fetch = RequestsHttpFetch(
        IngestionConfig(respect_robots_txt=True),
        robots=DenyAllRobots(),
    )
    importer = RecipeImporter(
        ingestion_db,
        config=IngestionConfig(respect_robots_txt=True),
        http_fetch=fetch,
        robots=DenyAllRobots(),
    )
    result = importer.import_from_url(_BLOG_URL)
    assert result.status == "failed"
    assert any("robots.txt" in err for err in result.errors)


def test_rate_limit_enforced_between_fetches() -> None:
    limiter = RateLimiter(0.2)
    stamps: list[float] = []
    stamps.append(time.monotonic())
    limiter.wait()
    stamps.append(time.monotonic())
    limiter.wait()
    stamps.append(time.monotonic())
    assert stamps[2] - stamps[1] >= 0.19
    assert stamps[1] - stamps[0] >= 0.0


def test_sqlite_idempotent_second_import(ingestion_db: sqlite3.Connection) -> None:
    importer = RecipeImporter(
        ingestion_db,
        config=IngestionConfig(respect_robots_txt=False),
        http_fetch=_json_ld_fixture_fetch(),
    )
    first = importer.import_from_url(_BLOG_URL)
    second = importer.import_from_url(_BLOG_URL)
    assert first.status == "success"
    assert second.status == "skipped"
    assert second.recipe_id == first.recipe_id

    rows = ingestion_db.execute("SELECT COUNT(*) AS c FROM recipes").fetchone()
    assert int(rows["c"]) == 1


def test_youtube_missing_captions_fails_clearly(ingestion_db: sqlite3.Connection) -> None:
    empty = YouTubeTranscriptPayload(video_id="vismai123abc", segments=())
    yt = FixtureYouTubeTranscriptPort({"vismai123abc": empty})
    importer = RecipeImporter(ingestion_db, youtube=yt)
    result = importer.import_from_url(_YT_URL)
    assert result.status == "failed"
    assert any("manual fallback" in e for e in result.errors)


def test_second_import_updates_when_content_changes(ingestion_db: sqlite3.Connection) -> None:
    importer = RecipeImporter(
        ingestion_db,
        config=IngestionConfig(respect_robots_txt=False),
        http_fetch=_json_ld_fixture_fetch(),
    )
    first = importer.import_from_url(_BLOG_URL)
    html_v2 = (_FIXTURES / "recipe_jsonld.html").read_text(encoding="utf-8").replace(
        "Tomato Pappu", "Tomato Pappu Deluxe"
    )
    fetch_v2 = FixedResponseFetch(
        {_BLOG_URL: HttpFetchResponse(url=_BLOG_URL, status_code=200, body=html_v2)}
    )
    importer_v2 = RecipeImporter(
        ingestion_db,
        config=IngestionConfig(respect_robots_txt=False),
        http_fetch=fetch_v2,
    )
    second = importer_v2.import_from_url(_BLOG_URL)
    assert second.status == "success"
    assert second.recipe_id == first.recipe_id
    recipe = ingestion_db.execute(
        "SELECT title FROM recipes WHERE id = ?", (first.recipe_id,)
    ).fetchone()
    assert recipe["title"] == "Tomato Pappu Deluxe"
    ings = fetch_recipe_ingredients(ingestion_db, first.recipe_id)
    assert len(ings) == 3