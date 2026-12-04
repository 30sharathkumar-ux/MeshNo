# Meshno's two clocks

All times are UTC epoch milliseconds. A claim revision describes a valid interval
`[valid_from, valid_to)` and a recorded interval `[known_from, known_to)`.
A missing end means open-ended. At an exact boundary the revision beginning
there takes effect. Slot revisions order commits within a millisecond. A
timestamp query includes the final commit at that millisecond. Within a slot,
a backward clock adjustment cannot move a new ruling ahead of an earlier one
in recorded history.

Claim values are stored as compact JSON scalars for every `value_type`. The
temporal reader decodes them before returning claim revisions. The schema
query named `claims_first_recorded_by` filters original recording timestamps
but returns current node properties; it is not an as-known snapshot.

## A March question with two answers

On April 1 the release reader records Python 3.12 as effective March 1.
On June 1 the operator corrects that assertion after reading the deployment
manifest. Python 3.11 had been running since March 1.

```text
Valid time             March 1        March 15                  →
April 1 knowledge      [3.12------------------------------------→
June 1 knowledge       [3.11------------------------------------→

Recorded time          April 1                    June 1        →
Original assertion     [accepted------------------)[retracted---→
Corrected assertion                               [accepted-----→
```

| Valid date requested | Knowledge cutoff | Answer |
|---|---|---|
| March 15 | March 31 | Empty; the first report arrives April 1 |
| March 15 | April 15 | 3.12 |
| March 15 | June 1 | 3.11 |

Use `IngestRequest(corrects_claim_id=original.claim_id, ...)` for an erroneous
value. The correction inherits the target's valid interval. Supply its own
source, agent, and idempotency key. Meshno checks the target and trust policy,
records the retraction at ingestion time, and links the replacement through
`CORRECTS`. Undo restores the target and preserves the recorded interval
during which the correction was accepted.

## World changes and late reports

For an ordinary change, supply the effective start without a correction target.
A replacement at B closes its predecessor at B even when learned months later.
A bounded change inside an existing interval preserves both outside pieces.

```text
before        A [------------- original -------------) D
after         A [original) B [temporary) C [original) D
```

If 3.12 is already known from January 2024 and a later report places 3.9
in 2023, the next known start caps the historical insertion.

```text
valid axis        Jan 2023                 Jan 2024
before report     [       unknown         )[3.12------------→
after report      [3.9--------------------)[3.12------------→
```

An earlier explicit end takes precedence over that cap. For example, if
the report ends in October 2023, October through January remains an explicit
gap. An interval ending exactly at a new start creates no gap or overlap.

## Queries

Construct `TemporalReader(store)` with a connected graph store. Pass canonical
`SlotKey` objects to the slot queries.

| Method | Returns |
|---|---|
| `value_valid_at(slot, T)` | Accepted revisions covering T using the latest knowledge |
| `value_known_at(slot, valid_T, known_T)` | Accepted revisions covering valid_T in the recorded-time snapshot |
| `history(slot)` | All revisions, including retired, retracted and quarantined evidence states |
| `timeline(entity)` | Revisions across the entity's attributes and scopes, ordered by valid start |
| `gaps(slot, start, end, known_T)` | Uncovered half-open spans inside the requested window |

Value queries return tuples so multi-valued predicates can return several claims.
An empty tuple means no accepted assertion covers the point. History and timeline
read claims and linked rulings in one graph query, then reconstruct previous
states from the field values saved before each mutation. This incurs read cost
proportional to the selected history. Older transactional rulings with before-images
work directly. A legacy undo missing its before-image marks the affected historical
revision incomplete; a point-in-time read requiring that snapshot raises
`IncompleteHistory`.
