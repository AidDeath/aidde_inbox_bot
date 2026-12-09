from . import admin, browse, capture, inline

routers = [browse.router, admin.router, inline.router, capture.router]
