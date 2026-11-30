import requests


#  temp,humi
A=(23.5,24.4)
B=(27.0,19.8)
C=(26.0,57.3)
D=(22.5,79.5)

P=(24,45)
def polygon_centroid(points):
    """
    Computes the centroid of a polygon.

    Args:
        points: List of (x, y) tuples in order around the polygon.
                Example: [(Ax,Ay), (Bx,By), (Dx,Dy), (Cx,Cy)]

    Returns:
        (cx, cy): Centroid coordinates.
    """
    area = 0.0
    cx = 0.0
    cy = 0.0

    n = len(points)

    for i in range(n):
        x0, y0 = points[i]
        x1, y1 = points[(i + 1) % n]

        cross = x0 * y1 - x1 * y0
        area += cross
        cx += (x0 + x1) * cross
        cy += (y0 + y1) * cross

    area *= 0.5

    # Degenerate polygon (all points on a line)
    if abs(area) < 1e-12:
        raise ValueError("Polygon area is zero.")

    cx /= (6.0 * area)
    cy /= (6.0 * area)

    return cx, cy


def distance_to_centroid(points, P):
    """
    Returns the x and y offset from point P to the polygon centroid.

    Args:
        points: [(Ax,Ay), (Bx,By), (Dx,Dy), (Cx,Cy)]
        P: (Px, Py)

    Returns:
        (dx, dy)
    """
    cx, cy = polygon_centroid(points)
    px, py = P

    return (
        cx - px,
        cy - py,
    )


cx, cy = polygon_centroid([A, B, C, D])
dx, dy = distance_to_centroid([A, B, C, D], P)

print(f"Centroid: ({cx:.2f}, {cy:.2f})")
print(f"dx = {dx:.2f}")
print(f"dy = {dy:.2f}")


base_url="http://192.168.100.12"

sensor=requests.get(f'{base_url}/aircon/get_sensor_info')
print(str(sensor.content))

