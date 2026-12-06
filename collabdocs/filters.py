import django_filters
from django.db.models import Q

from collabdocs.models import Document, Tag


class UUIDInFilter(django_filters.BaseInFilter, django_filters.UUIDFilter):
    """?workspace_in=<uuid>,<uuid>"""


class CharInFilter(django_filters.BaseInFilter, django_filters.CharFilter):
    """?status_in=draft,published"""


class DocumentFilter(django_filters.FilterSet):
    workspace = django_filters.UUIDFilter(field_name='workspace_id')
    workspace_in = UUIDInFilter(field_name='workspace_id', lookup_expr='in')
    created_by = django_filters.UUIDFilter(field_name='created_by_id')

    status = django_filters.ChoiceFilter(choices=Document.Status.choices)
    status_in = CharInFilter(field_name='status', lookup_expr='in')

    title = django_filters.CharFilter(field_name='title', lookup_expr='icontains')

    updated_after = django_filters.IsoDateTimeFilter(
        field_name='updated_at', lookup_expr='gte'
    )
    updated_before = django_filters.IsoDateTimeFilter(
        field_name='updated_at', lookup_expr='lte'
    )

    # version_count is annotated in DocumentViewSet.get_queryset()
    min_versions = django_filters.NumberFilter(
        field_name='version_count', lookup_expr='gte'
    )
    max_versions = django_filters.NumberFilter(
        field_name='version_count', lookup_expr='lte'
    )

    tag = django_filters.CharFilter(method='filter_tag')
    tag_in = CharInFilter(method='filter_tag_in')

    search = django_filters.CharFilter(method='filter_search')

    ordering = django_filters.OrderingFilter(
        fields=(
            ('updated_at', 'updated_at'),
            ('title', 'title'),
            ('version_count', 'version_count'),
        )
    )

    class Meta:
        model = Document
        fields = []

    def filter_tag(self, queryset, name, value):
        ids = Document.objects.filter(tags__name__iexact=value.strip()).values_list(
            'id', flat=True
        )
        return queryset.filter(id__in=ids)

    def filter_tag_in(self, queryset, name, value):
        names = [v.strip().casefold() for v in value if v.strip()]
        ids = Document.objects.filter(tags__name__in=names).values_list(
            'id', flat=True
        )
        return queryset.filter(id__in=ids)

    def filter_search(self, queryset, name, value):
        """OR search: any word may match the title, the content or a tag name."""
        query = Q()
        for term in value.split():
            tagged_ids = Document.objects.filter(
                tags__name__icontains=term
            ).values_list('id', flat=True)
            query |= (
                Q(title__icontains=term)
                | Q(content__icontains=term)
                | Q(id__in=tagged_ids)
            )
        return queryset.filter(query) if query else queryset


class TagFilter(django_filters.FilterSet):
    name = django_filters.CharFilter(field_name='name', lookup_expr='icontains')
    name_in = CharInFilter(method='filter_name_in')
    workspace = django_filters.UUIDFilter(method='filter_workspace')

    # document_count is annotated in TagViewSet.get_queryset()
    min_documents = django_filters.NumberFilter(
        field_name='document_count', lookup_expr='gte'
    )
    max_documents = django_filters.NumberFilter(
        field_name='document_count', lookup_expr='lte'
    )

    class Meta:
        model = Tag
        fields = []

    def filter_name_in(self, queryset, name, value):
        names = [v.strip().casefold() for v in value if v.strip()]
        return queryset.filter(name__in=names)

    def filter_workspace(self, queryset, name, value):
        tag_ids = Tag.documents.through.objects.filter(
            document__workspace_id=value
        ).values_list('tag_id', flat=True)
        return queryset.filter(id__in=tag_ids)