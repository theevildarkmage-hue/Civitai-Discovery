import json

import httpx
from social_fixture import credentials, envelope


class ActionProvider:
    def __init__(self, creator: int = 645, artwork: int = 2):
        self.artwork, self.creator = artwork, creator
        self.following = False
        self.reactions: set[str] = set()
        self.writes: list[str] = []
        self.calls: list[str] = []
        self.interrupt = False
        self.following_unavailable = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host == "civitai.red"
        assert request.headers["authorization"] == "Bearer " + credentials()[1]
        assert "cookie" not in request.headers
        operation = request.url.path.rsplit("/", 1)[-1]
        self.calls.append(operation)
        if request.method == "GET":
            if operation == "image.get":
                assert request.url.params["batch"] == "1"
                assert json.loads(request.url.params["input"]) == {
                    "0": {"json": {"id": self.artwork}}
                }
                return httpx.Response(
                    200,
                    json=[
                        envelope(
                            {
                                "id": self.artwork,
                                "user": {"id": self.creator},
                                "stats": {
                                    "reactionCountAllTime": 42,
                                    "likeCountAllTime": 7 + int("Like" in self.reactions),
                                    "heartCountAllTime": 22,
                                },
                            }
                        ).json()
                    ],
                )
            if operation == "reaction.getMyImageReactions":
                assert json.loads(request.url.params["input"]) == {
                    "json": {"imageIds": [self.artwork]}
                }
                return envelope({str(self.artwork): sorted(self.reactions)})
            assert operation == "user.getFollowingUsers"
            if self.following_unavailable:
                return httpx.Response(503)
            return envelope([self.creator] if self.following else [])
        assert request.method == "POST" and not request.url.params
        body = json.loads(request.content)["json"]
        self.writes.append(operation)
        if operation == "user.toggleFollow":
            assert body == {"targetUserId": self.creator}
            self.following = not self.following
        else:
            assert operation == "reaction.toggle"
            assert body["entityId"] == self.artwork and body["entityType"] == "image"
            self.reactions.symmetric_difference_update({body["reaction"]})
        if self.interrupt:
            raise httpx.ReadTimeout("simulated unknown write outcome", request=request)
        return envelope(None)
