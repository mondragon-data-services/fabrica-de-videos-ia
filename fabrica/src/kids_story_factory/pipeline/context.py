"""ProductionContext bundles the shared services every stage needs (no provider logic here)."""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import cached_property

from kids_story_factory.cache import HashCache
from kids_story_factory.config import Settings
from kids_story_factory.database import Database
from kids_story_factory.pipeline.budget import CostTracker
from kids_story_factory.pipeline.checkpoints import ManifestStore
from kids_story_factory.pipeline.retry import RetryPolicy
from kids_story_factory.providers.factory import ProviderOverrides, ProviderRegistry
from kids_story_factory.story.prompts import PromptLibrary


@dataclass
class ProductionContext:
    settings: Settings
    db: Database
    providers: ProviderRegistry
    store: ManifestStore
    cache: HashCache
    prompts: PromptLibrary
    costs: CostTracker
    batch_id: str | None = None
    extra: dict[str, object] = field(default_factory=dict)

    @property
    def retry_policy(self) -> RetryPolicy:
        return self.providers.retry_policy

    @cached_property
    def styles(self):  # type: ignore[no-untyped-def]
        from kids_story_factory.visual.visual_bible import StyleLibrary

        return StyleLibrary.load(self.settings.config_dir / "styles.yaml")

    @classmethod
    def build(cls, settings: Settings, *, overrides: ProviderOverrides | None = None,
              batch_id: str | None = None, db: Database | None = None) -> ProductionContext:
        database = db or Database(settings.path(settings.paths.database))
        return cls(
            settings=settings,
            db=database,
            providers=ProviderRegistry(settings, overrides),
            store=ManifestStore(settings),
            cache=HashCache(settings.path(settings.paths.cache)),
            prompts=PromptLibrary.load(settings.config_dir / "prompts.yaml"),
            costs=CostTracker(settings, database, batch_id),
            batch_id=batch_id,
        )
