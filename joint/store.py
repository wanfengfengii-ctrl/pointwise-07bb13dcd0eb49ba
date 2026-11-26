"""Persistent joint-listening offers, outcomes and local beat marks."""
from __future__ import annotations

import json
import sqlite3
from typing import Callable

from exhibit_core import Problem, fields, json_text, text, transaction
from media.stream import parse_audible, same_sound
from player.heard import Origin
from player.session_store import LocalSessions


OFFER_REQUEST_FIELDS = {
    'joint_id', 'a_session_id', 'a_sequence',
    'b_session_id', 'b_sequence',
}
OFFER_FIELDS = OFFER_REQUEST_FIELDS | {'b_audio', 'b_origin'}
ORIGIN_FIELDS = {'script_id', 'section_id', 'beat'}
RECEIPT_FIELDS = {'joint_id', 'session_id', 'sequence', 'audio', 'origin'}
OUTCOME_FIELDS = {'offer', 'status', 'receipt'}


def positive_integer(document: dict, key: str) -> int:
    value = document[key]
    if type(value) is not int or value < 1:
        raise Problem(400, 'invalid_request', f'{key} must be a positive integer.')
    return value


def parse_origin(document, *, name: str = 'origin') -> dict:
    if not isinstance(document, dict):
        raise Problem(400, 'invalid_request', f'{name} must be a JSON object.')
    fields(document, ORIGIN_FIELDS)
    return {
        'script_id': text(document['script_id'], f'{name}.script_id'),
        'section_id': text(document['section_id'], f'{name}.section_id'),
        'beat': positive_integer(document, 'beat'),
    }


def _coerce_offer_request(document) -> dict:
    return {
        'joint_id': text(document['joint_id'], 'joint_id'),
        'a_session_id': text(document['a_session_id'], 'a_session_id'),
        'a_sequence': positive_integer(document, 'a_sequence'),
        'b_session_id': text(document['b_session_id'], 'b_session_id'),
        'b_sequence': positive_integer(document, 'b_sequence'),
    }


def parse_offer_request(document) -> dict:
    if not isinstance(document, dict):
        raise Problem(400, 'invalid_request', 'Expected a JSON object.')
    fields(document, OFFER_REQUEST_FIELDS)
    return _coerce_offer_request(document)


def parse_offer(document) -> dict:
    if not isinstance(document, dict):
        raise Problem(400, 'invalid_request', 'offer must be a JSON object.')
    fields(document, OFFER_FIELDS)
    request = _coerce_offer_request(document)
    # Parsing canonicalizes sound encodings and rejects malformed pauses.
    b_audio = parse_audible(document['b_audio']).to_wire()
    b_origin = parse_origin(document['b_origin'], name='b_origin')
    return {**request, 'b_audio': b_audio, 'b_origin': b_origin}


def parse_receipt(document) -> dict:
    if not isinstance(document, dict):
        raise Problem(400, 'invalid_request', 'A played outcome requires a receipt object.')
    fields(document, RECEIPT_FIELDS)
    return {
        'joint_id': text(document['joint_id'], 'receipt.joint_id'),
        'session_id': text(document['session_id'], 'receipt.session_id'),
        'sequence': positive_integer(document, 'sequence'),
        'audio': parse_audible(document['audio']).to_wire(),
        'origin': parse_origin(document['origin'], name='receipt.origin'),
    }


def parse_outcome(document) -> dict:
    if not isinstance(document, dict):
        raise Problem(400, 'invalid_request', 'outcome must be a JSON object.')
    fields(document, OUTCOME_FIELDS)
    offer = parse_offer(document['offer'])
    status = document['status']
    if status not in ('played', 'released'):
        raise Problem(400, 'invalid_request', 'Outcome status must be played or released.')
    if status == 'played':
        receipt = parse_receipt(document['receipt'])
    else:
        if document['receipt'] is not None:
            raise Problem(400, 'invalid_request', 'A released outcome has a null receipt.')
        receipt = None
    return {'offer': offer, 'status': status, 'receipt': receipt}


def _same_json(left, right) -> bool:
    return json_text(left) == json_text(right)


class JointStore:
    """Owns the joint tables in one site database."""

    def __init__(self, path):
        self.path = path

    def initialize(self):
        with transaction(self.path, write=True) as db:
            db.execute('''CREATE TABLE IF NOT EXISTS joint_offers (
                joint_id TEXT PRIMARY KEY,
                a_session_id TEXT NOT NULL,
                a_sequence INTEGER NOT NULL,
                b_session_id TEXT NOT NULL,
                b_sequence INTEGER NOT NULL,
                request TEXT NOT NULL,
                offer TEXT NOT NULL,
                settled_outcome TEXT
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS joint_outcomes (
                joint_id TEXT PRIMARY KEY,
                action TEXT NOT NULL,
                offer TEXT NOT NULL,
                outcome TEXT NOT NULL
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS joint_resolve_offers (
                joint_id TEXT PRIMARY KEY,
                offer TEXT NOT NULL
            )''')
            db.execute('''CREATE TABLE IF NOT EXISTS joint_beat_marks (
                joint_id TEXT PRIMARY KEY,
                session_id TEXT NOT NULL UNIQUE REFERENCES sessions(session_id),
                sequence INTEGER NOT NULL,
                receipt TEXT NOT NULL,
                performed_here INTEGER NOT NULL CHECK (performed_here IN (0, 1)),
                UNIQUE(session_id, sequence)
            )''')

    def marks_for_session(self, session_id: str) -> dict[int, dict]:
        with transaction(self.path) as db:
            rows = db.execute(
                '''SELECT sequence, receipt, performed_here
                   FROM joint_beat_marks WHERE session_id = ? ORDER BY sequence''',
                (session_id,),
            ).fetchall()
        return {
            row['sequence']: {
                'joint_receipt': json.loads(row['receipt']),
                'performed_here': bool(row['performed_here']),
            }
            for row in rows
        }

    def pending_guard(self, session_id: str) -> Callable[[sqlite3.Connection, object], None]:
        def guard(db, _state):
            row = db.execute(
                '''SELECT joint_id FROM joint_offers
                   WHERE b_session_id = ? AND settled_outcome IS NULL LIMIT 1''',
                (session_id,),
            ).fetchone()
            if row is not None:
                raise Problem(
                    409, 'joint_settlement_pending',
                    'This room must settle its outstanding joint offer before advancing.',
                )
        return guard

    def create_offer(self, document) -> dict:
        data = parse_offer_request(document)
        joint_id = data['joint_id']
        with transaction(self.path, write=True) as db:
            existing = db.execute(
                'SELECT request, offer FROM joint_offers WHERE joint_id = ?', (joint_id,)
            ).fetchone()
            if existing is not None:
                if not _same_json(json.loads(existing['request']), data):
                    raise Problem(409, 'joint_conflict',
                                  'That joint ID already has different parameters.')
                return json.loads(existing['offer'])

            active = db.execute(
                '''SELECT joint_id FROM joint_offers
                   WHERE settled_outcome IS NULL LIMIT 1'''
            ).fetchone()
            if active is not None:
                raise Problem(409, 'joint_offer_busy',
                              'This site already has an unsettled joint offer.')

            state = LocalSessions._load(db, data['b_session_id'])
            sequence = data['b_sequence']
            if state.selected_script is None:
                raise Problem(409, 'choice_required',
                              'Choose a script before fixing a joint beat.')
            if state.position + 1 != sequence:
                raise Problem(409, 'joint_position_conflict',
                              'The joint offer must fix the current next beat.')
            track = state.package.track(state.selected_script)
            if sequence > len(track.beats):
                raise Problem(409, 'joint_position_conflict',
                              'The joint offer must fix an existing next beat.')
            source = track.beats[sequence - 1]
            offer = {
                **data,
                'b_audio': source.audio.to_wire(),
                'b_origin': Origin(
                    track.script_id, source.section_id, source.beat
                ).to_wire(),
            }
            db.execute(
                '''INSERT INTO joint_offers
                   (joint_id, a_session_id, a_sequence, b_session_id, b_sequence,
                    request, offer, settled_outcome)
                   VALUES (?, ?, ?, ?, ?, ?, ?, NULL)''',
                (joint_id, data['a_session_id'], data['a_sequence'],
                 data['b_session_id'], data['b_sequence'],
                 json_text(data), json_text(offer)),
            )
            return offer

    def resolve(self, document) -> dict:
        if not isinstance(document, dict):
            raise Problem(400, 'invalid_request', 'Expected a JSON object.')
        fields(document, {'offer', 'action'})
        offer = parse_offer(document['offer'])
        action = document['action']
        if action not in ('play', 'release'):
            raise Problem(400, 'invalid_request', 'action must be play or release.')
        joint_id = offer['joint_id']
        adjudication_error = None
        outcome = None

        with transaction(self.path, write=True) as db:
            existing = db.execute(
                'SELECT action, offer, outcome FROM joint_outcomes WHERE joint_id = ?',
                (joint_id,),
            ).fetchone()
            if existing is not None:
                if existing['action'] != action or not _same_json(
                        json.loads(existing['offer']), offer):
                    raise Problem(409, 'joint_decision_conflict',
                                  'A joint offer already has a different final decision.')
                return json.loads(existing['outcome'])

            bound = db.execute(
                'SELECT offer FROM joint_resolve_offers WHERE joint_id = ?',
                (joint_id,),
            ).fetchone()
            if bound is not None:
                if not _same_json(json.loads(bound['offer']), offer):
                    raise Problem(409, 'joint_conflict',
                                  'That joint ID already names a different original offer.')
            else:
                db.execute('INSERT INTO joint_resolve_offers VALUES (?, ?)',
                           (joint_id, json_text(offer)))

            try:
                if action == 'release':
                    # Release is an adjudication about the original offer and
                    # does not require A's playback position to stay unchanged.
                    LocalSessions._load(db, offer['a_session_id'])
                    outcome = {'offer': offer, 'status': 'released', 'receipt': None}
                else:
                    outcome = self._play(db, offer)
                db.execute(
                    'INSERT INTO joint_outcomes VALUES (?, ?, ?, ?)',
                    (joint_id, action, json_text(offer), json_text(outcome)),
                )
            except Problem as exc:
                # Keep the offer-id binding even when this play attempt fails;
                # no terminal outcome row is created.
                adjudication_error = exc

        if adjudication_error is not None:
            raise adjudication_error
        return outcome

    @staticmethod
    def _play(db, offer: dict) -> dict:
        session_id = offer['a_session_id']
        sequence = offer['a_sequence']
        state = LocalSessions._load(db, session_id)
        if state.selected_script is None:
            raise Problem(409, 'choice_required',
                          'Choose a script before playing a joint beat.')

        already = db.execute(
            'SELECT 1 FROM joint_beat_marks WHERE session_id = ? LIMIT 1',
            (session_id,),
        ).fetchone()
        if already is not None:
            raise Problem(409, 'joint_listen_used',
                          'This session has already completed its one joint listen.')

        if state.position + 1 != sequence:
            raise Problem(409, 'joint_position_conflict',
                          'A is no longer at the agreed joint beat.')
        track = state.package.track(state.selected_script)
        if sequence > len(track.beats):
            raise Problem(409, 'joint_position_conflict',
                          'The agreed joint beat is outside the selected script.')
        source = track.beats[sequence - 1]
        if not same_sound(source.audio, parse_audible(offer['b_audio'])):
            raise Problem(409, 'joint_audio_conflict',
                          'The complete audible beat does not match the joint offer.')

        # This is A's one external playback for the joint beat.
        db.execute(
            'INSERT INTO actual_beats VALUES (?, ?, ?)',
            (session_id, sequence, json_text(source.audio.to_wire())),
        )
        origin = Origin(track.script_id, source.section_id, source.beat)
        receipt = {
            'joint_id': offer['joint_id'],
            'session_id': session_id,
            'sequence': sequence,
            'audio': source.audio.to_wire(),
            'origin': origin.to_wire(),
        }
        db.execute(
            'INSERT INTO joint_beat_marks VALUES (?, ?, ?, ?, ?)',
            (offer['joint_id'], session_id, sequence, json_text(receipt), 1),
        )
        return {'offer': offer, 'status': 'played', 'receipt': receipt}

    def get_outcome(self, joint_id: str) -> dict:
        with transaction(self.path) as db:
            row = db.execute(
                'SELECT outcome FROM joint_outcomes WHERE joint_id = ?', (joint_id,)
            ).fetchone()
        if row is None:
            raise Problem(404, 'joint_outcome_not_found',
                          'No adjudicated joint outcome is available for that ID.')
        return json.loads(row['outcome'])

    def settle(self, document) -> dict:
        if not isinstance(document, dict):
            raise Problem(400, 'invalid_request', 'Expected a JSON object.')
        fields(document, {'outcome'})
        outcome = parse_outcome(document['outcome'])
        offer = outcome['offer']
        joint_id = offer['joint_id']

        with transaction(self.path, write=True) as db:
            row = db.execute(
                'SELECT offer, settled_outcome FROM joint_offers WHERE joint_id = ?',
                (joint_id,),
            ).fetchone()
            if row is None:
                raise Problem(409, 'joint_outcome_mismatch',
                              'No original joint offer matches this outcome.')
            stored_offer = json.loads(row['offer'])
            if not _same_json(stored_offer, offer):
                raise Problem(409, 'joint_outcome_mismatch',
                              'The outcome does not match the original joint offer.')

            if row['settled_outcome'] is not None:
                stored_outcome = json.loads(row['settled_outcome'])
                if not _same_json(stored_outcome, outcome):
                    raise Problem(409, 'joint_outcome_conflict',
                                  'A different outcome was already settled for this joint.')
                return stored_outcome

            if outcome['status'] == 'played':
                self._settle_played(db, stored_offer, outcome['receipt'])

            db.execute(
                'UPDATE joint_offers SET settled_outcome = ? WHERE joint_id = ?',
                (json_text(outcome), joint_id),
            )
            return outcome

    @staticmethod
    def _settle_played(db, offer: dict, receipt: dict) -> None:
        session_id = offer['b_session_id']
        sequence = offer['b_sequence']

        # The signed A receipt must identify this same offer.
        if (receipt['joint_id'] != offer['joint_id']
                or receipt['session_id'] != offer['a_session_id']
                or receipt['sequence'] != offer['a_sequence']
                or not _same_json(receipt['audio'], offer['b_audio'])):
            raise Problem(409, 'joint_outcome_mismatch',
                          'The receipt does not match the original joint offer.')

        state = LocalSessions._load(db, session_id)
        already = db.execute(
            'SELECT 1 FROM joint_beat_marks WHERE session_id = ? LIMIT 1',
            (session_id,),
        ).fetchone()
        if already is not None:
            raise Problem(409, 'joint_listen_used',
                          'This session has already completed its one joint listen.')
        if state.position + 1 != sequence:
            raise Problem(409, 'joint_position_conflict',
                          'B is no longer waiting at the agreed joint beat.')

        # Settlement records the listened prefix; it is not local playback here.
        db.execute(
            'INSERT INTO actual_beats VALUES (?, ?, ?)',
            (session_id, sequence, json_text(offer['b_audio'])),
        )
        db.execute(
            'INSERT INTO joint_beat_marks VALUES (?, ?, ?, ?, ?)',
            (offer['joint_id'], session_id, sequence,
             json_text(receipt), 0),
        )
