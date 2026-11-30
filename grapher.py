#!/usr/bin/env python3

import sqlite3
from time import sleep
from datetime import datetime

from smbus import SMBus
from PIL import ImageFont

from lib_oled96.lib_oled96 import ssd1306


# ----------------------------------------------------------
# Configuration
# ----------------------------------------------------------

DB_PATH = "home.db"

OLED_WIDTH = 128
OLED_HEIGHT = 64

GRAPH_TOP = 14
GRAPH_BOTTOM = 63
GRAPH_HEIGHT = GRAPH_BOTTOM - GRAPH_TOP

MAX_SAMPLES = 256

REFRESH_SECONDS = 5


# ----------------------------------------------------------
# OLED Initialization
# ----------------------------------------------------------

i2cbus = SMBus(1)
oled = ssd1306(i2cbus)

font_title = ImageFont.truetype("FreeSans.ttf", 10)
font_small = ImageFont.truetype("FreeSans.ttf", 8)


# ----------------------------------------------------------
# Database
# ----------------------------------------------------------

conn = sqlite3.connect(DB_PATH)
cursor = conn.cursor()


# ----------------------------------------------------------
# Database helpers
# ----------------------------------------------------------

def get_graphs():
    cursor.execute("""
        SELECT DISTINCT device, category
        FROM samples
        ORDER BY device, category
    """)
    return cursor.fetchall()


def get_samples(device, category):
    cursor.execute("""
        SELECT timestamp, value
        FROM (
            SELECT timestamp, value
            FROM samples
            WHERE device = ?
              AND category = ?
            ORDER BY timestamp DESC
            LIMIT ?
        )
        ORDER BY timestamp ASC
    """, (device, category, MAX_SAMPLES))

    return cursor.fetchall()


# ----------------------------------------------------------
# Drawing helpers
# ----------------------------------------------------------

def draw_graph(draw, values):

    if len(values) < 2:
        draw.text((5, 30), "No data", font=font_small, fill=1)
        return

    ymin = min(values)
    ymax = max(values)

    span = ymax - ymin

    if span < 0.001:
        span = 1.0

    margin = span * 0.05

    ymin -= margin
    ymax += margin

    span = ymax - ymin

    # border
    draw.rectangle(
        (0, GRAPH_TOP, OLED_WIDTH - 1, OLED_HEIGHT - 1),
        outline=1,
        fill=0
    )

    previous = None

    for i, value in enumerate(values):

        x = int(i * (OLED_WIDTH - 2) / (len(values) - 1))

        y = GRAPH_BOTTOM - int(
            ((value - ymin) / span) * (GRAPH_HEIGHT - 2)
        )

        x += 1

        if previous:
            draw.line((previous[0], previous[1], x, y), fill=1)

        previous = (x, y)

    # latest point
    draw.ellipse(
        (previous[0]-1, previous[1]-1,
         previous[0]+1, previous[1]+1),
        fill=1
    )

    draw.text(
        (0, GRAPH_TOP + 1),
        f"{ymax:.1f}",
        font=font_small,
        fill=1
    )

    draw.text(
        (0, OLED_HEIGHT - 10),
        f"{ymin:.1f}",
        font=font_small,
        fill=1
    )


# ----------------------------------------------------------
# Splash Screen
# ----------------------------------------------------------

draw = oled.canvas

draw.text((15, 20), "Home Dashboard", font=font_title, fill=1)
draw.text((25, 36), "Loading...", font=font_title, fill=1)

oled.display()

sleep(2)

oled.cls()


# ----------------------------------------------------------
# Main Loop
# ----------------------------------------------------------

while True:

    graphs = get_graphs()

    if not graphs:

        draw = oled.canvas

        draw.text((0, 20), "No graphs found", font=font_title, fill=1)

        oled.display()

        sleep(5)

        oled.cls()

        continue

    total = len(graphs)

    for index, (device, category) in enumerate(graphs):

        samples = get_samples(device, category)

        values = [v for _, v in samples]

        draw = oled.canvas

        # Clear display
        draw.rectangle((0, 0, OLED_WIDTH, OLED_HEIGHT), fill=0)

        # Header
        draw.text(
            (0, 0),
            device[:18],
            font=font_title,
            fill=1
        )

        page = f"{index+1}/{total}"
        draw.text(
            (95, 0),
            page,
            font=font_small,
            fill=1
        )

        draw.text(
            (0, 8),
            category[:18],
            font=font_small,
            fill=1
        )

        if values:
            latest = values[-1]
            draw.text(
                (80, 8),
                f"{latest:.1f}",
                font=font_small,
                fill=1
            )

        draw_graph(draw, values)

        oled.display()

        sleep(REFRESH_SECONDS)

        oled.cls()
