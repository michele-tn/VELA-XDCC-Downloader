"""Optional verification path (guided learning).

A short guided action for each of the 8 main commands. The step is ticked
when the action really happens in the session traffic, recognized by the
typed explanation of `CommandExplainer` (never from logs).
No score, no account: only ticks saved locally.
"""

from __future__ import annotations

from collections.abc import Set

from vela.core_irc.explainer import Direction, LearnTopic

CONSOLE = "console"

STEPS: tuple[LearnTopic, ...] = tuple(t for t in LearnTopic if not t.security)


def satisfies(
    topic: LearnTopic, direction: Direction, explanation_topic: LearnTopic | None, origin: str | None
) -> bool:
    """Is the `topic` step demonstrated by this event?"""
    out = direction == Direction.OUT
    match topic:
        case LearnTopic.NICK_USER:
            # Registration: NICK/USER sent on connection.
            return out and explanation_topic == LearnTopic.NICK_USER
        case LearnTopic.JOIN:
            # "Send the JOIN to a test channel yourself from the console".
            return out and explanation_topic == LearnTopic.JOIN and origin == CONSOLE
        case LearnTopic.PRIVMSG:
            # A message written by the user in the console.
            return out and explanation_topic == LearnTopic.PRIVMSG and origin == CONSOLE
        case LearnTopic.NOTICE:
            # A NOTICE received (from the server or a bot).
            return direction == Direction.IN and explanation_topic == LearnTopic.NOTICE
        case LearnTopic.CTCP:
            # A CTCP in any direction, including VERSION.
            return explanation_topic in (LearnTopic.CTCP, LearnTopic.CTCP_VERSION)
        case LearnTopic.DCC_SEND:
            # A DCC SEND offer received from a bot.
            return direction == Direction.IN and explanation_topic == LearnTopic.DCC_SEND
        case LearnTopic.DCC_RESUME_ACCEPT:
            # A DCC resume (RESUME sent or ACCEPT received).
            return explanation_topic == LearnTopic.DCC_RESUME_ACCEPT
        case LearnTopic.PING_PONG:
            # The PONG replying to the server's PING.
            return out and explanation_topic == LearnTopic.PING_PONG
        case _:
            return False


def newly_completed(
    done: Set[LearnTopic], direction: Direction, explanation_topic: LearnTopic | None, origin: str | None
) -> frozenset[LearnTopic]:
    """New steps demonstrated by the event, among those not yet completed."""
    return frozenset(t for t in STEPS if t not in done and satisfies(t, direction, explanation_topic, origin))
