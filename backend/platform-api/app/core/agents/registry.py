from dataclasses import dataclass


@dataclass(frozen=True)
class AgentDefinition:
    name: str
    version: str
    description: str


class AgentRegistry:
    def __init__(self):
        self._agents: dict[str, AgentDefinition] = {}

    def register(self, agent: AgentDefinition) -> None:
        self._agents[agent.name] = agent

    def list(self) -> list[AgentDefinition]:
        return list(self._agents.values())


agent_registry = AgentRegistry()
