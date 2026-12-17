from django.urls import path

from . import views

app_name = "switchboard"

# Fixed paths (Switchboard's docs/PROTOCOL.md): the manifest names them, so they never change.
urlpatterns = [
    path(".well-known/switchboard", views.well_known, name="manifest"),
    path("switchboard/authorize", views.authorize, name="authorize"),
    path("switchboard/v1/token", views.token, name="token"),
    path("switchboard/v1/", views.ping, name="ping"),
    path("switchboard/v1/actions/<str:name>", views.action, name="action"),
    path("switchboard/v1/options/<str:name>", views.options, name="options"),
    path("switchboard/v1/connection", views.disconnect, name="disconnect"),
    path("settings/switchboard/<str:connection_id>/", views.connection_log, name="log"),
    path("settings/switchboard/<str:connection_id>/disconnect/", views.connection_disconnect, name="connection_disconnect"),
    path("settings/switchboard/<str:connection_id>/remove/", views.connection_remove, name="connection_remove"),
]
