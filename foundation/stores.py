"""BaseStore: the only place that talks to the ORM.

A store is a thin, typed seam over one model. Services never touch a QuerySet
directly, so a rule like "every read is scoped to the owner" is enforceable by
reading one small class instead of auditing every call site.
"""
from __future__ import annotations

from typing import Generic, Iterable, TypeVar

from django.db import models

TModel = TypeVar("TModel", bound=models.Model)


class BaseStore(Generic[TModel]):
    model: type[TModel]

    def __init__(self, model: type[TModel] | None = None) -> None:
        if model is not None:
            self.model = model
        if getattr(self, "model", None) is None:
            raise TypeError(f"{type(self).__name__} needs a `model`")

    # --- reads ---------------------------------------------------------------

    def queryset(self) -> models.QuerySet[TModel]:
        return self.model._default_manager.all()

    def get(self, **filters) -> TModel | None:
        """None rather than DoesNotExist: absence is an ordinary outcome here,
        and the caller decides whether it is a 404, a 409 or nothing at all."""
        return self.queryset().filter(**filters).first()

    def exists(self, **filters) -> bool:
        return self.queryset().filter(**filters).exists()

    def list(self, **filters) -> list[TModel]:
        return list(self.queryset().filter(**filters))

    # --- writes --------------------------------------------------------------

    def create(self, **fields) -> TModel:
        return self.model._default_manager.create(**fields)

    def save(self, instance: TModel, *, fields: Iterable[str] | None = None) -> TModel:
        # update_fields keeps a targeted write targeted: it avoids clobbering a
        # column another transaction touched between our read and our write.
        instance.save(update_fields=list(fields) if fields else None)
        return instance

    def update(self, instance: TModel, **fields) -> TModel:
        for key, value in fields.items():
            setattr(instance, key, value)
        touched = list(fields)
        if any(f.name == "updated_at" for f in instance._meta.get_fields() if hasattr(f, "name")):
            if "updated_at" not in touched:
                touched.append("updated_at")
        return self.save(instance, fields=touched)
