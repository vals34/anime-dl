from enum import Enum


class SupportedPlayers(str, Enum):
    STREAMTAPE = "streamtape"
    VOE = "voe"
    MYTV = "mytv"
    # VIDMOLY = "vidmoly"  # Future support


class VideoQuality(str, Enum):
    Q_720 = "720"
    Q_1080 = "1080"
    BEST = "best"
