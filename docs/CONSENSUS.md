# Consensus

This document explains what validators check, why the rule is shaped this way, and what it cannot catch.

## One rule, on every write

The contract has a single write method. `record` fetches the published catalogue, filters it, walks it and stores twenty two fields. The leader returns a JSON object. The validator fetches the same catalogue itself, repeats the whole computation, and compares:

```python
return proposed == checked
```

That equality covers the site, the radius, the magnitude floor, the window, the claimed count, the number of earthquakes counted, the verdict, the largest magnitude with its day and place, the first and last event days, the strongest alert level, the tsunami count, the unreviewed count, every drop counter and the source string. No field is decided by the leader alone, and nothing is merged across nodes. State is written only after `run_nondet` returns, so a disagreement leaves no record behind.

The caller supplies the circle, the floor, the window and the claim, all validated before the non deterministic block runs. The URL is built from those inputs, so a leader cannot read a catalogue for a different circle or a wider window than the record key names, and cannot lower the magnitude floor to inflate the count.

## One fetch, one computation

Only one document is read. The validator re-reads it and redoes the filtering and the walk, so it does not check the leader's number, it recomputes it. A leader that returned a plausible count gains nothing, because the count is compared along with the drop counters that produced it.

The linter shaped part of the code. The fetch sits inline in the leader function rather than inside a helper, because a `gl.nondet` call has to be reachable from the equivalence principle block. Everything below the fetch takes the reply body as a string, which is also what lets the validator call the same code again with no special treatment.

## The reply is a list of events, and the type filter decides the answer

The reply is a GeoJSON FeatureCollection. Three guards run before any event is read.

The first is shape: the body must parse as JSON, must be an object, must hold a `features` list, and must hold no more than 8000 entries. A host that returns an HTML error page, a bare array, or a document keyed differently reverts the call instead of being read as an empty catalogue. The size guard exists because a quiet circle and an unfiltered continental query look the same in code and only one of them is a reasonable thing to fetch.

The second is per entry: every entry must be an object with a `properties` object. An entry that is not cannot be filtered, and skipping it silently would change the count without saying so.

The third is the filter that carries the meaning of the contract. The catalogue publishes several kinds of seismic event, and only `type` equal to `earthquake` is counted. Quarry blasts, explosions, mining explosions and ice quakes are dropped and counted in `dropped_other_type`. This is not a rare case: in the live Utah window 12 of 22 entries were mining explosions, so the filter halves the answer. A contract without it would agree with itself perfectly and answer a different question.

An entry with no magnitude cannot be compared with a floor, so it is dropped into `dropped_missing_magnitude` rather than treated as zero. An entry with no usable time is dropped into `dropped_missing_time`. A repeated identifier is counted once and the repeat goes into `dropped_duplicate`, because paginated replies can repeat an event at a page boundary, and a double count near a threshold is exactly the kind of error a witness must not make.

The review status is not a filter, and that is a deliberate decision. `reviewed` and `automatic` entries are both counted, with the automatic ones also tallied in `unreviewed`. Filtering them out would make the count depend on how recently a human had looked at the region, and would be invisible to a reader of the stored record.

## An empty reply is data here

Most witnesses built on a published list have to treat an empty reply as a failure, because an empty list usually means the query missed rather than that the world is empty. This contract inverts that. A quiet region genuinely has no events of a given size in a year, so a reply with no entries is a valid answer: the count is zero, the largest event fields are empty, and the verdict is computed against the claim.

The distinction matters for how the contract can fail safely. It cannot fall back on "no data", so it guards the shape of the reply instead, and it stores the number of entries the reply held next to the number it counted. A reader can see that 22 entries became 10, or that 0 entries stayed 0, without having to trust an unstated assumption.

## Magnitudes and days without floats

Magnitudes arrive as JSON numbers and would become floats, so the reply is parsed with `json.loads(body, parse_float=str, parse_int=str)` and every magnitude enters as text. `_magnitude_1e2` splits that text at the decimal point and returns hundredths, rounding half up from a third decimal, so `4.13` becomes 413 and a bare `5` becomes 500. Choosing the largest event means comparing these integers, and an integer tie is broken by the earlier timestamp, which is deterministic on both nodes.

Event times arrive as epoch milliseconds. The contract divides by 86400000 and subtracts the constant 7305, the number of days between 1 January 1970 and 1 January 1990, which gives the same day numbering the window bounds use. A window is a closed range of those day numbers, so an event at 23:59:59 on the end day is inside it and one at 00:00:00 the next day is outside. Both conversions were checked against Python's own `datetime` on 20,000 random dates and on four millisecond values that sit exactly on day boundaries.

The request itself is built without floats. Millidegrees become decimal degrees by integer division and zero padding, and hundredths of a magnitude become a decimal the same way, so the query carries `latitude=39.300` and `minmagnitude=2.50` exactly. A test pins that formatting, because a silent change in it would change which events the catalogue returns and every node would agree on the new answer.

## Determinism boundaries

| Value | Deterministic | Under consensus |
| --- | --- | --- |
| the response | no | yes, through equality of every derived field |
| the request URL | yes, built from validated inputs with integer formatting | yes |
| the set of counted events | yes, one filter rule over the reply | yes, and the drop counters are compared |
| `largest_magnitude_1e2` and its tie break | yes, integer comparison and earliest timestamp | yes |
| `first_day` and `last_day` | yes, day number arithmetic | yes |
| `highest_alert` and `tsunami_flagged` | yes, a fixed ordering over the stored fields | yes |
| `verdict` | yes, from the count and the claimed count | yes |
| caller inputs | yes, validated before any fetch | yes, all seven are in the record key |

## What this rule stops

| Attempted by a leader | Stopped by |
| --- | --- |
| Report a count the catalogue does not support | the walk is recomputed from the same reply |
| Count quarry blasts and explosions as earthquakes | the filter is in the shared code and the drop counters are compared |
| Count a repeated event twice | the duplicate guard is shared and its counter is compared |
| Report the largest event wrong | the magnitude, day and place of the largest are all compared |
| Move the count by one to match the claim | the count is recomputed, and the verdict follows it |
| Read a smaller circle or a lower floor | the URL is built from validated inputs |
| Read a wider window than the key names | the window is an input and every event day is checked against it |
| Change the verdict without changing the count | the verdict is recomputed from the recomputed count |
| Return a record from an earlier call | every field is recomputed from a fresh fetch |
| Write anything when validators disagree | state is written only after `run_nondet` returns |

## What it cannot catch

One catalogue is trusted. Every node reads the same publisher, so a wrong event list served consistently would be preserved faithfully. Consensus here means agreement on what the catalogue said, not agreement on what the ground did. A second catalogue would close that gap and is not implemented.

The radius is not verified. The contract sends a circle and trusts the publisher to respect it, and it checks the type, the floor and the window itself but never the distance. A reply that included an event just outside the circle would be counted unless the window or the floor excluded it. Storing a distance is not possible without doing geodesy in the contract, and that would introduce trigonometry into consensus code that currently contains none.

Completeness is the publisher's, not the contract's. The catalogue merges contributing networks of different sensitivity, and a low count near the magnitude floor describes the network over that region as much as it describes the earth. The floor of 2.50 is a deliberate compromise between a reply that is comparable across regions and a reply that is small enough to read.

Magnitudes are estimates. Two agencies can publish different values for the same earthquake, and the contract stores whichever number the reply carried. A claim that was true against one agency's value can be false against another's, and the record would show the disagreement as a change in the count rather than as a disagreement.

The classification is the publisher's too. A shallow industrial event that nobody reviewed can be typed as an earthquake, and the contract would count it, because the type field is the only signal available. The filter reduces the problem rather than solving it.

A record is a snapshot. The catalogue is revised continuously, review status changes, and magnitudes are updated after further analysis. Nothing here re-reads a window that was already recorded, so a later revision does not move an existing record and no record declares which revision of the catalogue it saw.

The window is at most 366 days and the reply at most 8000 entries. A larger question reverts instead of being split across several fetches, which keeps one record equal to one computation.

Host trust rests on TLS. The response is not signed and no signature is checked. The source string records which circle, floor and window were read, not that a particular server answered.

## Why exact equality and not a tolerance

Every stored field is an integer or a string, and both nodes derive them from the same reply with the same integer rules. There is no rounding in the walk, no float, and no measurement with an error bar. The only place where a tolerance might tempt someone is the magnitude floor, and a tolerance there would be meaningless: an event either clears the floor the caller named or it does not.

Where two nodes could legitimately differ is if the publisher revised the catalogue between their fetches, and that case ends in a disagreement and a retry. For a witness whose whole output is a count compared with a claim, a compromise count would be worse than no count at all.
