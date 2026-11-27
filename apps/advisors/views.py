from rest_framework.decorators import api_view
from rest_framework.response import Response


@api_view(["GET"])
def me(request):
    advisor = request.user.advisor
    return Response({"id": advisor.id, "name": advisor.name, "email": advisor.email, "language": advisor.language,
                     "username": request.user.username})
