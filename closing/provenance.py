from dataclasses import dataclass

from media.stream import AudibleBeat, parse_audible
from player.heard import Origin


@dataclass(frozen=True)
class RecordBeat:
    sequence: int
    audio: AudibleBeat
    origin: Origin
    joint_receipt: dict | None = None
    performed_here: bool | None = None

    @classmethod
    def from_wire(cls, document):
        origin = Origin(**document['origin'])
        return cls(
            document['sequence'],
            parse_audible(document['audio']),
            origin,
            document.get('joint_receipt'),
            document.get('performed_here'),
        )

    def to_wire(self):
        document = {'sequence': self.sequence, 'audio': self.audio.to_wire(),
                    'origin': self.origin.to_wire()}
        if self.joint_receipt is not None:
            document['joint_receipt'] = self.joint_receipt
            document['performed_here'] = self.performed_here
        return document


def build_record_beats(snapshot):
    return tuple(
        RecordBeat(beat.sequence, beat.audio, beat.origin,
                   beat.joint_receipt, beat.performed_here)
        for beat in snapshot.beats
    )
