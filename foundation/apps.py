from django.apps import AppConfig


class FoundationConfig(AppConfig):
    name = "foundation"

    def ready(self) -> None:
        # Registers the system checks that refuse to boot on a bad secret.
        from foundation import checks  # noqa: F401
