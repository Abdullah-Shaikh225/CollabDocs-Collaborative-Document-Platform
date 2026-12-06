import re

from rest_framework import serializers

from collabdocs.models import Tag

TAG_NAME_PATTERN = re.compile(r'^[\w\- ]+$')


def normalize_tag_name(raw_name):
    """Trim, collapse spaces and lower-case a tag name ("  Python  " -> "python")."""
    return ' '.join(str(raw_name).split()).casefold()


def validate_tag_name(name):
    """Shared rules for a *normalized* tag name. Raises ValidationError."""
    if len(name) < 2:
        raise serializers.ValidationError(
            'Tag names must be at least 2 characters long.'
        )
    if len(name) > 100:
        raise serializers.ValidationError(
            'Tag names cannot exceed 100 characters.'
        )
    if not TAG_NAME_PATTERN.match(name):
        raise serializers.ValidationError(
            'Tag names may only contain letters, numbers, spaces, '
            'hyphens and underscores.'
        )
    return name


class TagSerializer(serializers.ModelSerializer):
    document_count = serializers.SerializerMethodField()

    class Meta:
        model = Tag
        fields = ('id', 'name', 'document_count')
        read_only_fields = ('id', 'document_count')
        # The view returns 409 for duplicates, so skip DRF's built-in 400 unique check.
        extra_kwargs = {'name': {'validators': []}}

    def get_document_count(self, obj):
        count = getattr(obj, 'document_count', None)
        if count is None:
            count = obj.documents.count()
        return count

    def validate_name(self, value):
        return validate_tag_name(normalize_tag_name(value))