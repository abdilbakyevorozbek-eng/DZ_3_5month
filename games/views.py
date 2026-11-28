import logging
import hashlib
from decimal import Decimal, InvalidOperation

from django.core.cache import cache
from django.db.models import Prefetch
from django.http import JsonResponse

from rest_framework import filters, status, viewsets
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from rest_framework.views import APIView

from .models import Game, Platform, Developer
from .serializers import GameSerializer, DeveloperSerializer


logger = logging.getLogger(__name__)
CACHE_TTL = 60


def cached_response(request, get_response):
    cache_key = "games-api:" + hashlib.md5(
        request.get_full_path().encode("utf-8")
    ).hexdigest()

    cached_data = cache.get(cache_key)

    if cached_data is not None:
        return Response(cached_data)

    response = get_response()

    if response.status_code == status.HTTP_200_OK:
        cache.set(cache_key, response.data, CACHE_TTL)

    return response


def invalidate_games_cache():
    cache.clear()


def games_plain_django(request):
    data = list(
        Game.objects.values(
            "id", "title", "genre", "rating", "released"
        )
    )
    return JsonResponse(data, safe=False)


class HelloAPIView(APIView):

    def get(self, request):
        return Response({
            "message": "Hello, DRF!",
            "status": "It works on my machine"
        })


class GameViewSet(viewsets.ModelViewSet):
    serializer_class = GameSerializer

    filter_backends = [
        filters.SearchFilter,
        filters.OrderingFilter
    ]

    search_fields = [
        "title",
        "genre",
        "developer__name"
    ]

    ordering_fields = [
        "title",
        "rating",
        "released",
        "created_at"
    ]

    ordering = ["-created_at", "-id"]

    def get_queryset(self):
        queryset = Game.objects.select_related(
            "developer"
        ).prefetch_related(
            Prefetch(
                "platforms",
                queryset=Platform.objects.order_by("name")
            )
        )

        genre = self.request.query_params.get("genre")
        developer_id = self.request.query_params.get("developer")
        platform_id = self.request.query_params.get("platform")

        if genre:
            queryset = queryset.filter(genre=genre)

        if developer_id:
            queryset = queryset.filter(developer_id=developer_id)

        if platform_id:
            queryset = queryset.filter(platforms__id=platform_id)

        min_rating = self.request.query_params.get("min_rating")
        max_rating = self.request.query_params.get("max_rating")

        if min_rating is not None or max_rating is not None:
            try:
                min_value = Decimal(min_rating) if min_rating is not None else None
                max_value = Decimal(max_rating) if max_rating is not None else None

            except InvalidOperation:
                raise ValidationError({
                    "rating": "Укажите число от 0 до 10."
                })

            if any(
                value is not None and not value.is_finite()
                for value in (min_value, max_value)
            ):
                raise ValidationError({
                    "rating": "Укажите конечное число от 0 до 10."
                })

            if any(
                value is not None and not Decimal("0") <= value <= Decimal("10")
                for value in (min_value, max_value)
            ):
                raise ValidationError({
                    "rating": "Рейтинг должен быть от 0 до 10."
                })

            if (
                min_value is not None
                and max_value is not None
                and min_value > max_value
            ):
                raise ValidationError({
                    "rating": "min_rating не может быть больше max_rating."
                })

            if min_value is not None:
                queryset = queryset.filter(rating__gte=min_value)

            if max_value is not None:
                queryset = queryset.filter(rating__lte=max_value)

        return queryset.distinct()

    def list(self, request, *args, **kwargs):
        return cached_response(
            request,
            lambda: super(GameViewSet, self).list(
                request, *args, **kwargs
            )
        )

    def retrieve(self, request, *args, **kwargs):
        return cached_response(
            request,
            lambda: super(GameViewSet, self).retrieve(
                request, *args, **kwargs
            )
        )

    def perform_create(self, serializer):
        serializer.save()
        logger.info("Создана игра")
        invalidate_games_cache()

    def perform_update(self, serializer):
        serializer.save()
        invalidate_games_cache()

    def perform_destroy(self, instance):
        instance.delete()
        invalidate_games_cache()


class DeveloperGameViewSet(viewsets.ReadOnlyModelViewSet):
    serializer_class = GameSerializer

    def get_queryset(self):
        return Game.objects.filter(
            developer_id=self.kwargs["developer_pk"]
        ).select_related(
            "developer"
        ).prefetch_related(
            Prefetch(
                "platforms",
                queryset=Platform.objects.order_by("name")
            )
        )

    def list(self, request, *args, **kwargs):
        return cached_response(
            request,
            lambda: super(DeveloperGameViewSet, self).list(
                request, *args, **kwargs
            )
        )


# =====================================
# DEVELOPER CRUD API
# =====================================

class DeveloperListAPIView(APIView):

    # GET - список разработчиков
    def get(self, request):
        developers = Developer.objects.all()
        serializer = DeveloperSerializer(developers, many=True)

        return Response(serializer.data)

    # POST - создание разработчика
    def post(self, request):
        serializer = DeveloperSerializer(data=request.data)

        if serializer.is_valid():
            serializer.save()

            return Response(
                serializer.data,
                status=status.HTTP_201_CREATED
            )

        return Response(
            serializer.errors,
            status=status.HTTP_400_BAD_REQUEST
        )


class DeveloperDetailAPIView(APIView):

    def get_object(self, pk):
        try:
            return Developer.objects.get(pk=pk)

        except Developer.DoesNotExist:
            return None

    # GET - один разработчик
    def get(self, request, pk):
        developer = self.get_object(pk)

        if developer is None:
            return Response(
                {"error": "Developer not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = DeveloperSerializer(developer)

        return Response(serializer.data)

    # PUT - полное обновление
    def put(self, request, pk):
        developer = self.get_object(pk)

        if developer is None:
            return Response(
                {"error": "Developer not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = DeveloperSerializer(
            developer,
            data=request.data
        )

        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)

        return Response(
            serializer.errors,
            status=status.HTTP_400_BAD_REQUEST
        )

    # PATCH - частичное обновление
    def patch(self, request, pk):
        developer = self.get_object(pk)

        if developer is None:
            return Response(
                {"error": "Developer not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        serializer = DeveloperSerializer(
            developer,
            data=request.data,
            partial=True
        )

        if serializer.is_valid():
            serializer.save()
            return Response(serializer.data)

        return Response(
            serializer.errors,
            status=status.HTTP_400_BAD_REQUEST
        )

    # DELETE - удаление
    def delete(self, request, pk):
        developer = self.get_object(pk)

        if developer is None:
            return Response(
                {"error": "Developer not found"},
                status=status.HTTP_404_NOT_FOUND
            )

        developer.delete()

        return Response(
            status=status.HTTP_204_NO_CONTENT
        )