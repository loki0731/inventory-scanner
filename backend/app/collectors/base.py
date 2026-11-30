from abc import ABC, abstractmethod
from app.domain.inventory import CollectionStatus, RawInventory
class Collector(ABC):
    name: str = "collector"
    @abstractmethod
    async def collect(self, connection, inventory: RawInventory) -> CollectionStatus | None: ...
