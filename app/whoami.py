"""Prints the claims of the JWT-SVID this workload gets for the gateway's
audience, and how long the token is valid."""
import base64
import json
import os

from spiffe import WorkloadApiClient

client = WorkloadApiClient()
try:
    token = client.fetch_jwt_svid(audience={os.environ["GATEWAY_AUDIENCE"]}).token
finally:
    client.close()

payload = token.split(".")[1]
claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
print("sub:", claims["sub"])
print("aud:", claims["aud"])
print("iss:", claims["iss"])
print("valid for:", claims["exp"] - claims["iat"], "seconds")
