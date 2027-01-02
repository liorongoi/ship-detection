import sys

# OpenVINO reports its use to Google Analytics if this package is there. The installer leaves it
# out, but pip brings it with OpenVINO. Nothing in the worker may contact anything (SEC-2).
sys.modules["openvino_telemetry"] = None  # type: ignore[assignment]
