"""
QRNE-X ONNX Inference Service
Handles model loading, inference with timeout, and online adapter tuning.
"""

import numpy as np
import asyncio
import structlog
import hashlib
from typing import Optional, Tuple
from dataclasses import dataclass
from pathlib import Path

logger = structlog.get_logger()


@dataclass
class InferenceResult:
    """Result from ONNX model inference."""
    port_logits: np.ndarray     # 3-dim logits for output port selection
    isolation_estimate: float   # Predicted isolation in dB
    loss_estimate: float        # Predicted insertion loss in dB
    confidence: float           # Model confidence [0, 1]
    timed_out: bool = False     # Whether inference was cut short


class ONNXService:
    """
    ONNX Runtime inference service with:
      - Hard timeout enforcement (8ms default)
      - Online adapter tuning (lightweight gradient updates)
      - Model hot-swap support
      - Warm-up on initialization

    Input vector: [σ_real0, σ_imag0, σ_real1, σ_imag1, u0, u1, u2, u3]
    Output: port_logits (3-dim), isolation_estimate, loss_estimate, confidence
    """

    def __init__(self, timeout_ms: int = 8):
        self._session = None
        self._model_hash: Optional[str] = None
        self._timeout_s = timeout_ms / 1000.0
        self._adapter_weights: Optional[np.ndarray] = None
        self._inference_count = 0
        self._use_mock = True  # Default to mock until real model loaded

        logger.info("onnx_service_initialized", mode="mock", timeout_ms=timeout_ms)

    def load_model(self, model_path: str) -> bool:
        """
        Load an ONNX model from disk.
        Returns True on success, falls back to mock on failure.
        """
        path = Path(model_path)
        if not path.exists():
            logger.warning("onnx_model_not_found", path=model_path, fallback="mock_inference")
            self._use_mock = True
            return False

        try:
            import onnxruntime as ort

            # Compute SHA-256 hash for model versioning
            with open(path, "rb") as f:
                self._model_hash = hashlib.sha256(f.read()).hexdigest()

            self._session = ort.InferenceSession(
                str(path),
                providers=["CPUExecutionProvider"],
            )
            self._use_mock = False

            # Warm up with a dummy inference (prevents cold-start latency)
            dummy_input = np.zeros((1, 8), dtype=np.float32)
            input_name = self._session.get_inputs()[0].name
            self._session.run(None, {input_name: dummy_input})

            logger.info("onnx_model_loaded", hash=self._model_hash[:12], path=model_path)
            return True

        except Exception as e:
            logger.error("onnx_model_load_failed", error=str(e), fallback="mock_inference")
            self._use_mock = True
            return False

    async def infer(
        self,
        sigma: np.ndarray,
        input_vector: np.ndarray,
    ) -> InferenceResult:
        """
        Run inference with hard timeout enforcement.

        Args:
            sigma: Current state vector σ ∈ ℂ² (complex128)
            input_vector: Normalized signal input (float64, shape (4,))

        Returns:
            InferenceResult with port logits, estimates, and confidence
        """
        self._inference_count += 1

        if self._use_mock:
            return self._mock_inference(sigma, input_vector)

        try:
            result = await asyncio.wait_for(
                self._run_inference(sigma, input_vector),
                timeout=self._timeout_s,
            )
            return result

        except asyncio.TimeoutError:
            logger.warning(
                "inference_timeout",
                timeout_ms=self._timeout_s * 1000,
                inference_count=self._inference_count,
            )
            return InferenceResult(
                port_logits=np.array([0.33, 0.33, 0.34]),
                isolation_estimate=25.0,
                loss_estimate=2.0,
                confidence=0.0,
                timed_out=True,
            )

    async def _run_inference(
        self,
        sigma: np.ndarray,
        input_vector: np.ndarray,
    ) -> InferenceResult:
        """Execute ONNX Runtime inference (may be offloaded to thread)."""

        # Build 8-element feature vector
        features = np.array([
            sigma[0].real, sigma[0].imag,
            sigma[1].real, sigma[1].imag,
            input_vector[0], input_vector[1],
            input_vector[2], input_vector[3],
        ], dtype=np.float32).reshape(1, 8)

        # Run in thread pool to avoid blocking the event loop
        loop = asyncio.get_event_loop()
        output = await loop.run_in_executor(
            None,
            self._sync_inference,
            features,
        )

        return output

    def _sync_inference(self, features: np.ndarray) -> InferenceResult:
        """Synchronous ONNX inference (runs in thread pool)."""
        input_name = self._session.get_inputs()[0].name
        outputs = self._session.run(None, {input_name: features})

        # Expected outputs: [port_logits, isolation, loss, confidence]
        port_logits = outputs[0][0]

        # Apply online adapter contribution if available
        if self._adapter_weights is not None:
            port_logits = port_logits + self._adapter_weights

        # Softmax for proper probability distribution
        exp_logits = np.exp(port_logits - np.max(port_logits))
        port_probs = exp_logits / exp_logits.sum()

        isolation = float(outputs[1][0]) if len(outputs) > 1 else 30.0
        loss = float(outputs[2][0]) if len(outputs) > 2 else 1.5
        confidence = float(outputs[3][0]) if len(outputs) > 3 else float(np.max(port_probs))

        return InferenceResult(
            port_logits=port_probs,
            isolation_estimate=isolation,
            loss_estimate=loss,
            confidence=np.clip(confidence, 0.0, 1.0),
        )

    def _mock_inference(
        self,
        sigma: np.ndarray,
        input_vector: np.ndarray,
    ) -> InferenceResult:
        """
        Deterministic mock inference for development/testing.
        Produces physically plausible routing outputs based on sigma state.
        """
        # Use sigma magnitude to influence port selection
        sigma_mag = np.abs(sigma)
        norm = np.linalg.norm(sigma_mag)

        # Generate port logits from sigma state (deterministic but state-dependent)
        raw_logits = np.array([
            sigma_mag[0] * input_vector[0],
            sigma_mag[1] * input_vector[1] if len(input_vector) > 1 else 0.3,
            norm * 0.3,
        ])

        # Softmax
        exp_logits = np.exp(raw_logits - np.max(raw_logits))
        port_probs = exp_logits / exp_logits.sum()

        # Confidence based on how decisive the prediction is
        confidence = float(np.max(port_probs))

        # Isolation estimate (higher confidence → better isolation)
        isolation = 25.0 + confidence * 15.0  # Range: 25–40 dB

        # Loss estimate (inverse relationship with confidence)
        loss = 3.0 - confidence * 2.0  # Range: 1–3 dB

        return InferenceResult(
            port_logits=port_probs,
            isolation_estimate=isolation,
            loss_estimate=loss,
            confidence=confidence,
        )

    def update_adapter(self, recent_decisions: list) -> None:
        """
        Lightweight online adapter tuning.
        Called every N events (default 50) off the critical path.
        Only adapter parameters update — base ONNX model is frozen.
        """
        if not recent_decisions or len(recent_decisions) < 10:
            return

        # Simple exponential moving average of confidence → adapter bias
        confidences = [d.get("confidence", 0.5) for d in recent_decisions]
        mean_conf = np.mean(confidences)

        # Adapt port bias toward historically successful ports
        port_counts = np.zeros(3)
        for d in recent_decisions:
            if d.get("mode") == "hybrid":
                port = d.get("output_port", 1) - 1
                port_counts[port] += 1

        if port_counts.sum() > 0:
            port_bias = port_counts / port_counts.sum() - 1/3
            self._adapter_weights = port_bias * 0.1  # Small learning rate
        else:
            self._adapter_weights = None

        logger.info(
            "adapter_updated",
            mean_confidence=mean_conf,
            adapter_weights=self._adapter_weights.tolist() if self._adapter_weights is not None else None,
            decision_count=len(recent_decisions),
        )

    @property
    def model_hash(self) -> Optional[str]:
        return self._model_hash

    @property
    def is_mock(self) -> bool:
        return self._use_mock
