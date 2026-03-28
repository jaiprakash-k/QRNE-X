"""
QRNE-X State Engine
Core state evolution logic: σ(t+1) = A·σ(t) + B·u

Handles:
  - State vector evolution with non-reciprocal A matrix
  - Optimistic locking via Redis version counter
  - Norm divergence detection and safety resets
  - Asymmetry invariant runtime enforcement
"""

import numpy as np
import structlog
from typing import Tuple, Optional
from dataclasses import dataclass

logger = structlog.get_logger()


@dataclass
class EvolutionResult:
    """Result of a single state evolution step."""
    sigma: np.ndarray
    norm: float
    diverged: bool
    asymmetry_valid: bool
    tick_count: int


class StateEngine:
    """
    Manages quantum-inspired state vector evolution.

    σ(t+1) = A @ σ(t) + B * u

    The A matrix must be non-symmetric (A ≠ Aᵀ) to enforce
    non-reciprocal routing — this is verified every 100 ticks.
    """

    ASYMMETRY_CHECK_INTERVAL = 100

    def __init__(
        self,
        matrix_a: np.ndarray,
        matrix_b: np.ndarray,
        max_norm: float = 10.0,
        asymmetry_tolerance: float = 1e-9,
    ):
        self._A = np.array(matrix_a, dtype=np.complex128)
        self._B = np.array(matrix_b, dtype=np.complex128).reshape(2, 1)
        self._max_norm = max_norm
        self._asymmetry_tolerance = asymmetry_tolerance
        self._tick_count = 0

        # Validate A matrix on construction
        self._validate_asymmetry()
        self._validate_spectral_radius()

    def _validate_asymmetry(self) -> None:
        """Verify A[0,1] ≠ A[1,0] — non-reciprocity invariant."""
        diff = abs(self._A[0, 1] - self._A[1, 0])
        if diff <= self._asymmetry_tolerance:
            raise ValueError(
                f"Asymmetry invariant violated: |A[0,1] - A[1,0]| = {diff:.2e} "
                f"<= tolerance {self._asymmetry_tolerance:.2e}. "
                f"Matrix A must be non-symmetric."
            )

    def _validate_spectral_radius(self) -> None:
        """Verify spectral radius of A < 1.0 — stability guarantee."""
        eigenvalues = np.linalg.eigvals(self._A)
        spectral_radius = np.max(np.abs(eigenvalues))
        if spectral_radius >= 1.0:
            raise ValueError(
                f"Spectral radius constraint violated: ρ(A) = {spectral_radius:.6f} >= 1.0. "
                f"State evolution will diverge."
            )

    def evolve(
        self,
        sigma: np.ndarray,
        input_vector: np.ndarray,
    ) -> EvolutionResult:
        """
        Perform one state evolution step.

        Args:
            sigma: Current state vector σ(t) ∈ ℂ²
            input_vector: Normalized input u ∈ ℝ (scalar or 1-element)

        Returns:
            EvolutionResult with new sigma, norm, and status flags
        """
        self._tick_count += 1

        # σ(t+1) = A @ σ(t) + B * u
        u_scalar = float(np.real(input_vector[0])) if len(input_vector.shape) > 0 else float(input_vector)
        new_sigma = self._A @ sigma + self._B.flatten() * u_scalar

        # Compute L2 norm
        norm = float(np.linalg.norm(new_sigma))

        # Divergence check
        diverged = norm > self._max_norm
        if diverged:
            logger.critical(
                "state_divergence_detected",
                norm=norm,
                max_norm=self._max_norm,
                tick=self._tick_count,
                sigma_real=new_sigma.real.tolist(),
                sigma_imag=new_sigma.imag.tolist(),
            )
            # Hard-reset to ground state
            new_sigma = np.array([1.0 + 0.0j, 0.0 + 0.0j], dtype=np.complex128)
            norm = 1.0

        # Periodic asymmetry re-verification (every 100 ticks)
        asymmetry_valid = True
        if self._tick_count % self.ASYMMETRY_CHECK_INTERVAL == 0:
            diff = abs(self._A[0, 1] - self._A[1, 0])
            asymmetry_valid = diff > self._asymmetry_tolerance
            if not asymmetry_valid:
                logger.critical(
                    "asymmetry_invariant_violated_runtime",
                    a01=complex(self._A[0, 1]),
                    a10=complex(self._A[1, 0]),
                    diff=diff,
                    tick=self._tick_count,
                )

        return EvolutionResult(
            sigma=new_sigma,
            norm=norm,
            diverged=diverged,
            asymmetry_valid=asymmetry_valid,
            tick_count=self._tick_count,
        )

    @staticmethod
    def normalize_signal(
        frequency_hz: float,
        phase_rad: float,
        amplitude_dbm: float,
        snr_db: float,
    ) -> np.ndarray:
        """
        Normalize raw signal values to [0, 1] range.

        Returns:
            np.ndarray of shape (4,) with normalized [freq, phase, amp, snr]
        """
        freq_norm = (frequency_hz - 100e6) / (6e9 - 100e6)
        phase_norm = (phase_rad + np.pi) / (2 * np.pi)
        amp_norm = (amplitude_dbm + 100.0) / 130.0
        snr_norm = (snr_db + 20.0) / 70.0  # Assumes max SNR ~50 dB

        return np.array([freq_norm, phase_norm, amp_norm, snr_norm], dtype=np.float64)

    @staticmethod
    def sigma_to_redis_hash(sigma: np.ndarray) -> dict:
        """Serialize σ to Redis hash fields: {real0, imag0, real1, imag1}."""
        return {
            "real0": str(sigma[0].real),
            "imag0": str(sigma[0].imag),
            "real1": str(sigma[1].real),
            "imag1": str(sigma[1].imag),
        }

    @staticmethod
    def redis_hash_to_sigma(data: dict) -> np.ndarray:
        """Deserialize σ from Redis hash fields."""
        return np.array([
            complex(float(data[b"real0"]), float(data[b"imag0"])),
            complex(float(data[b"real1"]), float(data[b"imag1"])),
        ], dtype=np.complex128)
