"""Shared coordination capability contracts, independent of runtime adapters."""

from abc import ABC, abstractmethod


class RecoverableMemoryCoordinator(ABC):
    """Nominal contract for a single-process, recoverable in-memory event tail.

    A backend's mode string alone does not establish this guarantee. Only a
    coordinator implementation that owns this lifecycle should opt in.
    """

    @abstractmethod
    async def health(self) -> bool:
        """Whether the coordinator can currently accept turn work."""
        raise NotImplementedError
