"""Validated on-disk representation of an explicitly generated profile report."""

from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field

Count = Annotated[int, Field(ge=0, le=250_000)]
Percent = Annotated[float, Field(ge=0, le=100)]
Label = Annotated[str, Field(min_length=1, max_length=320)]
Reference = Annotated[int, Field(gt=0, le=2**53 - 1)]
Timestamp = Annotated[int, Field(ge=0, le=8_640_000_000_000_000)]


class ProfileModel(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class ReactionPoint(ProfileModel):
    reaction: Label
    count: Count
    percent: Percent


class TagPoint(ProfileModel):
    name: Label
    images: Count
    percent: Percent


class CreativePoint(TagPoint):
    lift: float | None = Field(ge=0, allow_inf_nan=False)


class DistinctivePoint(ProfileModel):
    name: Label
    images: Count
    lift: float = Field(ge=0, allow_inf_nan=False)


class WeightedPoint(ProfileModel):
    name: Label
    weight: float = Field(ge=0, le=3)


class ModelPoint(ProfileModel):
    version: Reference
    percent: Percent
    images: Count
    model: Reference | None
    modelName: Label | None
    versionName: Label | None


class UploadHistory(ProfileModel):
    covered: bool
    oldest: Timestamp | None
    newest: Timestamp | None
    tagged: Count
    distinctTags: Count
    signals: list[CreativePoint] = Field(max_length=16)


class ReactionHistory(ProfileModel):
    scanned: Count
    tagged: Count
    complete: bool


class SavedReport(ProfileModel):
    reactionSample: Count
    baselineSample: Count
    recentWorks: Count
    uploadHistory: UploadHistory | None
    reactionHistory: ReactionHistory | None = None
    recentReactedWorks: Count
    recentReactionMix: list[ReactionPoint] = Field(max_length=5)
    distinctTags: Count
    partial: bool
    topTags: list[TagPoint] = Field(max_length=16)
    distinctiveTags: list[DistinctivePoint] = Field(max_length=16)
    styleTags: list[WeightedPoint] = Field(max_length=16)
    models: list[ModelPoint] = Field(max_length=16)
