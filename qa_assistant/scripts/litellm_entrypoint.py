"""Apply the shared tracing flag before starting the LiteLLM proxy."""

import os
import sys
from pathlib import Path

import yaml


def configure_callbacks(config: dict, tracing_enabled: bool) -> dict:
    if not tracing_enabled:
        settings = config["litellm_settings"]
        for key in ("success_callback", "failure_callback", "callbacks"):
            if key in settings:
                settings[key] = [callback for callback in settings[key] if callback != "langsmith"]
    return config


def main() -> None:
    source = Path("/app/config.yaml")
    destination = Path("/tmp/litellm-config.yaml")
    config = yaml.safe_load(source.read_text())
    configure_callbacks(config, os.environ.get("LANGSMITH_TRACING") == "true")
    destination.write_text(yaml.safe_dump(config, sort_keys=False))
    os.execv(
        "/app/docker/prod_entrypoint.sh",
        ["/app/docker/prod_entrypoint.sh", "--config", str(destination), *sys.argv[1:]],
    )


if __name__ == "__main__":
    main()
