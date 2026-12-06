from aqt.qt import QRect


POPUP_SIZES = {"preview": (460, 320), "review": (640, 480)}


def is_click_through(config):
    return config["click_through"] and not config["urgent"]


def popup_geometry(area, config, content_height=None):
    width, height = POPUP_SIZES[config["mode"]]
    scale = config["window_scale"] / 100
    width = min(round(width * scale), area.width())
    height = min(round(height * scale) if content_height is None else content_height, area.height())
    left = area.left()
    right = area.right() - width + 1
    top = area.top()
    bottom = area.bottom() - height + 1
    positions = {
        "top_left": (left, top),
        "top_right": (right, top),
        "bottom_left": (left, bottom),
        "bottom_right": (right, bottom),
        "center": (
            area.left() + (area.width() - width) // 2,
            area.top() + (area.height() - height) // 2,
        ),
    }
    x, y = positions.get(config["window_position"], positions["bottom_right"])
    return QRect(x, y, width, height)
