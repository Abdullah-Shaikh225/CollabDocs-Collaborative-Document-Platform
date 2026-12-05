from rest_framework import serializers

from collabdocs.models import Document, DocumentVersion, Workspace


class DocumentSerializer(serializers.ModelSerializer):
    workspace = serializers.PrimaryKeyRelatedField(
        queryset=Workspace.objects.all(),
    )
    created_by = serializers.PrimaryKeyRelatedField(read_only=True)
    tags = serializers.SlugRelatedField(
        many=True,
        read_only=True,
        slug_field='name',
    )

    class Meta:
        model = Document
        fields = (
            'id',
            'title',
            'content',
            'workspace',
            'created_by',
            'status',
            'updated_at',
            'tags',
        )
        read_only_fields = ('id', 'created_by', 'updated_at', 'tags')


class DocumentVersionSerializer(serializers.ModelSerializer):
    class Meta:
        model = DocumentVersion
        fields = ('id', 'version_number', 'content', 'saved_by', 'saved_at')
        read_only_fields = ('id', 'saved_by', 'saved_at')


class DocumentTagsInputSerializer(serializers.Serializer):
    tags = serializers.ListField(
        child=serializers.CharField(max_length=100, allow_blank=False),
        allow_empty=False,
    )

    def validate_tags(self, tags):
        normalized = [name.strip().casefold() for name in tags]
        if any(not name for name in normalized):
            raise serializers.ValidationError('Tag names cannot be blank.')
        if any(len(name) > 100 for name in normalized):
            raise serializers.ValidationError(
                'Tag names cannot exceed 100 characters after normalization.'
            )
        return list(dict.fromkeys(normalized))
