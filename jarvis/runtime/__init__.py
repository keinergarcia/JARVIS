"""Runtime services that are not part of the capture/voice pipeline."""

from .residency import DEFAULT_BUDGET_GB, ModelSlot, ResidencyManager

__all__ = ["DEFAULT_BUDGET_GB", "ModelSlot", "ResidencyManager"]
