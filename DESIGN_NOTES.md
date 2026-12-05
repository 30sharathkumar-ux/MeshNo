# Design notes

The assignment specified these ideas. The public references below describe related concepts and give readers background. They are concept-level references and do not imply that this project implements the cited specifications.

- **Temporal validity windows.** Facts can be true over a start-inclusive, end-exclusive interval. Meshno records `valid_from` and `valid_to` on each claim. [PostgreSQL temporal concepts](https://wiki.postgresql.org/wiki/SQL2011Temporal)
- **Supersession.** A later effective claim can end its predecessor's valid interval while retaining history and a decision record. [SQL Server temporal tables](https://learn.microsoft.com/azure/azure-sql/temporal-tables)
- **Provenance.** Retain the entities and agents involved in an assertion so a reader can inspect its origin. [W3C PROV data model](https://www.w3.org/TR/prov-dm/)
- **Contradiction flagging.** Incompatible claims for a single-valued slot can require review. Constraints provide a general model for identifying incompatible assertions. [OWL 2 primer, property characteristics](https://www.w3.org/TR/owl2-primer/#Property_Characteristics)
- **Bi-temporal modeling.** Valid time describes when a fact applies, while recorded time describes when the system knew it. [Teradata temporal concepts](https://docs.teradata.com/r/Enterprise_IntelliFlex_VMware/Temporal-Table-Support/Basic-Temporal-Concepts/Transaction-Time-and-Valid-Time)
- **Dependency invalidation.** A derived assertion may need re-evaluation when supporting information changes. Provenance models describe derivation and invalidation as distinct concepts. [W3C PROV constraints](https://www.w3.org/TR/prov-constraints/)

No code was copied from these public sources for this delivery. The references document concepts, and the project code follows the assignment's own model and behavior.
