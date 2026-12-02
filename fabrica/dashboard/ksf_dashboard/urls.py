from django.urls import path

from ksf_dashboard import views

urlpatterns = [
    path("", views.stories, name="stories"),
    path("queue/", views.queue, name="queue"),
    path("failed/", views.failed, name="failed"),
    path("costs/", views.costs, name="costs"),
    path("assets/", views.assets, name="assets"),
    path("youtube/", views.youtube, name="youtube"),
    path("quality/", views.quality, name="quality"),
    path("jobs/", views.jobs, name="jobs"),
    path("story/<str:story_id>/", views.story_detail, name="story"),
    path("story/<str:story_id>/action/<str:action>/", views.story_action, name="story_action"),
    path("media/<path:relative>", views.media, name="media"),
]
