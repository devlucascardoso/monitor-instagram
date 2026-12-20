from dataclasses import dataclass, field


PROVIDER_FAILURE_STATUSES = frozenset({"blocked", "provider_error", "timeout", "unknown"})


@dataclass
class ProviderCircuitState:
    """Stop repeated calls to unhealthy providers during one run.

    Example: ProviderCircuitState(threshold=3, circuit_providers={"instasaved"})
    """

    threshold: int
    circuit_providers: set[str]
    consecutive_failures: dict[str, int] = field(default_factory=dict)
    opened_providers: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        if self.threshold < 1:
            raise ValueError(f"threshold invalido: {self.threshold!r}. Esperado inteiro maior ou igual a 1")

    def should_skip(self, provider: str) -> bool:
        """Return whether a provider circuit is open.

        Example: state.should_skip("instasaved") is False before failures.
        """
        return provider in self.opened_providers

    def record_status(self, provider: str, status: str) -> bool:
        """Record an outcome and return whether it opened the circuit now.

        Example: state.record_status("instasaved", "timeout") records one failure.
        """
        if provider not in self.circuit_providers:
            return False
        if status not in PROVIDER_FAILURE_STATUSES:
            self.consecutive_failures[provider] = 0
            return False
        failure_count = self.consecutive_failures.get(provider, 0) + 1
        self.consecutive_failures[provider] = failure_count
        if failure_count < self.threshold or provider in self.opened_providers:
            return False
        self.opened_providers.add(provider)
        return True
