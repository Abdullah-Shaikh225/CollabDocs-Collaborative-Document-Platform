
from rest_framework import serializers

from collabdocs.models import Document, Tag, WorkspaceMember

import re


TAG_NAME_PATTERN = re.compile(r'^[\w\- ]+$')


def normalize_tag_name(raw_name):
    return ' '.join(str(raw_name).split()).casefold()


def validate_tag_name(name):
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

    documents = serializers.PrimaryKeyRelatedField(
        many=True,
        queryset=Document.objects.all(),
        required=False,
        write_only=True,
    )

    class Meta:
        model = Tag
        fields = ('id', 'name', 'document_count', 'documents')
        read_only_fields = ('id', 'document_count')
        extra_kwargs = {'name': {'validators': []}}

    def get_document_count(self, obj):
        count = getattr(obj, 'document_count', None)

        if count is None:
            count = obj.documents.count()

        return count

    def validate_name(self, value):
        return validate_tag_name(normalize_tag_name(value))

    def validate_documents(self, documents):
        user = self.context['request'].user

        workspace_ids = {
            document.workspace_id for document in documents
        }

        editable_workspace_ids = set(
            WorkspaceMember.objects.filter(
                workspace_id__in=workspace_ids,
                user=user,
                role__in=(
                    WorkspaceMember.Role.ADMIN,
                    WorkspaceMember.Role.EDITOR,
                ),
            ).values_list('workspace_id', flat=True)
        )

        if editable_workspace_ids != workspace_ids:
            raise serializers.ValidationError(
                'You must be an editor or admin in every document workspace.'
            )

        return documents
