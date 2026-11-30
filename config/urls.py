from django.contrib import admin
from django.urls import include, path
from rest_framework.routers import DefaultRouter
from rest_framework_simplejwt.views import TokenObtainPairView, TokenRefreshView

from apps.advisors.views import me
from apps.cases.views import CaseViewSet, cases_stream
from apps.channels import internal, web
from apps.clients.views import ClientViewSet
from apps.evals.views import latest, live as evals_live
from apps.stats import views as stats_views

router = DefaultRouter(trailing_slash=False)
router.register("clients", ClientViewSet, basename="client")
router.register("cases", CaseViewSet, basename="case")

api = [
    path("health", web.health),
    # public chat
    path("chat/session", web.chat_session),
    path("chat/message", web.chat_message),
    path("chat/history", web.chat_history),
    path("chat/upload", web.chat_upload),
    path("demo/scenarios", web.demo_scenarios),
    path("demo/reset", web.demo_reset),
    path("demo/live", web.demo_live),
    # panel
    path("auth/login", TokenObtainPairView.as_view()),
    path("auth/refresh", TokenRefreshView.as_view()),
    path("me", me),
    path("cases/stream", cases_stream),
    path("", include(router.urls)),
    # n8n
    path("internal/channel/in", internal.channel_in),
    path("internal/cases/<int:case_id>/build-rag", internal.build_rag),
    path("internal/cases/<int:case_id>/notified", internal.notified),
    # evals
    path("evals/latest", latest),
    path("evals/live", evals_live),
    # usage statistics
    path("track", stats_views.track),
    path("stats", stats_views.stats),
]

urlpatterns = [
    path("api/admin/", admin.site.urls),
    path("api/", include(api)),
]
