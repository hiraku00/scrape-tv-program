from dataclasses import dataclass


@dataclass
class Episode:
    program_name: str
    channel: str
    title: str
    url: str
    broadcast_time: str = ""
