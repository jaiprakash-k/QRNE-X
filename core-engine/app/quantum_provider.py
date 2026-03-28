"""
QRNE-X Quantum Provider Interface
Abstraction layer for quantum state and noise sources.

Implementations:
  - MockProvider     : Deterministic simulation (development + testing)
  - SimProvider      : Stochastic noise model (staging load tests)
  - HardwareProvider : NV-center / real RF hardware (future integration)
"""

from abc import ABC, abstractmethod
import numpy as np
from typing import Tuple
from enum import Enum


class ProviderMode(str, Enum):
    MOCK = "mock"
    SIM = "sim"
    HARDWARE = "hardware"


class QuantumProvider(ABC):
    """
    Interface: QuantumProvider
      ├── get_state()  → ComplexVector (σ ∈ ℂ²)
      └── get_noise()  → float (SNR estimate)

    Mode is set at session initialization and never changes mid-session.
    The application core never calls hardware APIs directly — only this interface.
    """

    @abstractmethod
    def get_state(self) -> np.ndarray:
        """Return a complex-valued 2-element state vector σ ∈ ℂ²."""
        ...

    @abstractmethod
    def get_noise(self) -> float:
        """Return current noise level as SNR estimate (dB)."""
        ...

    @abstractmethod
    def get_initial_state(self) -> np.ndarray:
        """Return the ground state σ(0) for session initialization."""
        ...


class MockProvider(QuantumProvider):
    """
    Deterministic simulation for development and testing.
    Returns predictable, repeatable values.
    """

    def __init__(self, seed: int = 42):
        self._rng = np.random.default_rng(seed)
        self._state = np.array([1.0 + 0.0j, 0.0 + 0.0j], dtype=np.complex128)

    def get_state(self) -> np.ndarray:
        return self._state.copy()

    def get_noise(self) -> float:
        """Return a fixed, deterministic SNR for reproducible testing."""
        return 15.0  # 15 dB — typical clean signal

    def get_initial_state(self) -> np.ndarray:
        """Ground state initialization: σ(0) = [1+0j, 0+0j]."""
        return np.array([1.0 + 0.0j, 0.0 + 0.0j], dtype=np.complex128)


class SimProvider(QuantumProvider):
    """
    Stochastic noise model for staging and load testing.
    Injects realistic noise patterns while remaining fully software-based.
    """

    def __init__(self, seed: int | None = None, noise_floor_db: float = 10.0):
        self._rng = np.random.default_rng(seed)
        self._noise_floor = noise_floor_db
        self._state = self.get_initial_state()

    def get_state(self) -> np.ndarray:
        # Add small quantum noise to the current state
        noise = self._rng.normal(0, 0.01, 2) + 1j * self._rng.normal(0, 0.01, 2)
        return self._state + noise

    def get_noise(self) -> float:
        """Stochastic SNR with realistic fluctuations (Gaussian jitter)."""
        return float(self._noise_floor + self._rng.normal(0, 2.0))

    def get_initial_state(self) -> np.ndarray:
        return np.array([1.0 + 0.0j, 0.0 + 0.0j], dtype=np.complex128)


class HardwareProvider(QuantumProvider):
    """
    Placeholder for real NV-center / RF hardware integration.
    Raises NotImplementedError until hardware SDK is integrated.
    """

    def __init__(self):
        raise NotImplementedError(
            "HardwareProvider requires NV-center SDK integration. "
            "Use MockProvider or SimProvider for development."
        )

    def get_state(self) -> np.ndarray:
        raise NotImplementedError

    def get_noise(self) -> float:
        raise NotImplementedError

    def get_initial_state(self) -> np.ndarray:
        raise NotImplementedError


def create_provider(mode: str, seed: int | None = None) -> QuantumProvider:
    """Factory function to create the appropriate QuantumProvider."""
    providers = {
        ProviderMode.MOCK: lambda: MockProvider(seed=seed or 42),
        ProviderMode.SIM: lambda: SimProvider(seed=seed),
        ProviderMode.HARDWARE: lambda: HardwareProvider(),
    }

    if mode not in providers:
        raise ValueError(f"Unknown quantum mode: {mode}. Expected one of: {list(providers.keys())}")

    return providers[ProviderMode(mode)]()
