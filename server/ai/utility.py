"""Small deterministic Utility AI scorers for NPC behavior goals."""
from dataclasses import dataclass

from .states import (
    ATTACK, CHASE, FLEE, GRAZE, INVESTIGATE, PATROL, REST, RETURN,
    SEEK_FOOD, WANDER,
)


@dataclass(frozen=True)
class Goal:
    state: str
    score: float
    reason: str


def choose_goal(candidates):
    """Choose the highest-scoring goal; stable ordering resolves score ties."""
    candidates = tuple(candidates)
    if not candidates:
        raise ValueError("Utility AI requires at least one candidate goal")
    return max(enumerate(candidates), key=lambda pair: (pair[1].score, -pair[0]))[1]


def choose_hostile_goal(*, visible_target, can_attack, memory_valid,
                        memory_confidence, returning_home, outside_leash):
    """Score available hostile goals by urgency, not by a fixed branch chain."""
    candidates = [Goal(PATROL, 30.0, "patrolling assigned territory")]
    if visible_target:
        candidates.append(Goal(
            ATTACK if can_attack else CHASE,
            100.0 if can_attack else 90.0,
            "target is within attack reach" if can_attack
            else "visible target outside attack reach",
        ))
    if memory_valid:
        investigate_score = 70.0 * memory_confidence
        candidates.append(Goal(
            INVESTIGATE, investigate_score,
            "investigating last known target position",
        ))
    if returning_home or outside_leash:
        candidates.append(Goal(
            RETURN, 60.0 if returning_home else 65.0,
            "returning to home after pursuit or leash break",
        ))
    return choose_goal(candidates)


def choose_wildlife_goal(*, threat_memory_valid, memory_confidence,
                         on_forage, grazing_active, hunger=1.0):
    """Score wildlife needs using the shared, deterministic goal selector.

    A remembered threat remains the top priority for its configured memory
    window. Its urgency fades with confidence, while preserving the species'
    existing flee duration. Forage behavior competes underneath that priority.
    """
    candidates = []
    if threat_memory_valid:
        confidence = min(1.0, max(0.0, memory_confidence))
        # A valid threat memory commits prey to fleeing for its species-defined
        # memory window: the 70-point floor stays above every food/wander goal
        # (whose maximum is 60). Confidence changes urgency, not the flee deadline.
        flee_score = 70.0 + 30.0 * confidence
        candidates.append(Goal(
            FLEE, flee_score, "escaping a remembered threat",
        ))

    hunger = min(1.0, max(0.0, float(hunger)))
    if on_forage and grazing_active:
        # Grazing competes with wandering: a well-fed animal explores,
        # while a hungry one prioritizes feeding.
        candidates.append(Goal(
            GRAZE, 20.0 + 40.0 * hunger, "grazing on forage",
        ))
        candidates.append(Goal(
            WANDER, 35.0, "wandering despite available forage",
        ))
    elif on_forage:
        candidates.append(Goal(WANDER, 40.0, "leaving a grazed forage tile"))
    else:
        candidates.append(Goal(
            SEEK_FOOD, 30.0 + 20.0 * hunger,
            "searching for forage",
        ))
        candidates.append(Goal(
            WANDER, 35.0, "wandering while food need is low",
        ))

    return choose_goal(candidates)



def choose_villager_goal(*, scheduled_state, energy, resting):
    """Keep the village schedule unless the resident needs recovery."""
    energy = min(1.0, max(0.0, float(energy)))
    candidates = [
        Goal(scheduled_state, 40.0, "following the village schedule"),
    ]
    if energy <= 0.2:
        candidates.append(Goal(
            REST, 80.0 + (0.2 - energy) * 50.0,
            "resting because energy is critically low",
        ))
    elif resting and energy < 0.8:
        candidates.append(Goal(
            REST, 80.0, "recovering energy before resuming the schedule",
        ))
    return choose_goal(candidates)
