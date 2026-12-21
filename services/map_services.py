# import requests

# ORS_API_KEY = "eyJvcmciOiI1YjNjZTM1OTc4NTExMTAwMDFjZjYyNDgiLCJpZCI6IjU3ZDJjZmVhYjNkZTQxZjdiYjM0OWU3YmNhYWE5OTdkIiwiaCI6Im11cm11cjY0In0="

# def get_route(origin_lat, origin_lng, dest_lat, dest_lng):

#     url = "https://api.openrouteservice.org/v2/directions/driving-car/geojson"
#     headers = {
#         "Authorization": ORS_API_KEY,
#         "Content-Type": "application/json"
#     }

#     body = {
#         "coordinates": [
#             [origin_lng, origin_lat],
#             [dest_lng, dest_lat]
#         ]
#     }

#     response = requests.post(url, json=body, headers=headers)
#     print("Status Code:", response.status_code)
#     print("Response:")
#     print(response.text)

#     if response.status_code != 200:
#         return {
#         "error": response.text
#     }
#     data = response.json()
#     import json
#     print(json.dumps(data, indent=2))
  

#     if "routes" not in data:
#         print(data)
#         return None

#     summary = data["routes"][0]["summary"]

#     geometry = data["routes"][0]["geometry"]["coordinates"]

#     # Convert [lng, lat] to [lat, lng] for Leaflet
#     coordinates = [[lat, lng] for lng, lat in geometry]

#     return {
#         "distance": round(summary["distance"] / 1000, 2),
#         "duration": round(summary["duration"] / 60, 1),
#         "coordinates": coordinates
#     }



import requests
import json

ORS_API_KEY = "eyJvcmciOiI1YjNjZTM1OTc4NTExMTAwMDFjZjYyNDgiLCJpZCI6IjU3ZDJjZmVhYjNkZTQxZjdiYjM0OWU3YmNhYWE5OTdkIiwiaCI6Im11cm11cjY0In0="


def get_route(origin_lat, origin_lng, dest_lat, dest_lng):

    url = "https://api.openrouteservice.org/v2/directions/driving-car/geojson"

    headers = {
        "Authorization": ORS_API_KEY,
        "Content-Type": "application/json"
    }

    body = {
        "coordinates": [
            [origin_lng, origin_lat],
            [dest_lng, dest_lat]
        ]
    }

    response = requests.post(url, json=body, headers=headers)

    print("Status Code:", response.status_code)
    print("Response:")
    print(response.text)

    if response.status_code != 200:
        return None

    data = response.json()

    print("========== ORS JSON ==========")
    print(json.dumps(data, indent=2))
    print("================================")

    # GeoJSON response
    if "features" not in data:
        return None

    feature = data["features"][0]

    summary = feature["properties"]["summary"]

    geometry = feature["geometry"]["coordinates"]

    # Convert [longitude, latitude] -> [latitude, longitude]
    coordinates = []

    for lng, lat in geometry:
        coordinates.append([lat, lng])

    return {
        "distance": round(summary["distance"] / 1000, 2),
        "duration": round(summary["duration"] / 60, 1),
        "coordinates": coordinates
    }