from django.apps import AppConfig


class CollabdocsConfig(AppConfig):
    name = 'collabdocs'

    def ready(self):
        import collabdocs.signals  # noqa: F401
