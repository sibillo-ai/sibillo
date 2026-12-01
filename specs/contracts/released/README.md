# Released contracts

The public API's contract as each instance release published it:
`openapi-X.Y.Z.yaml` for the release `vX.Y.Z`, identical to
`../openapi.yaml` at its tag. A `spec:` change adds the copy before the
tag, and the release check refuses a release without it. Alpha
pre-releases keep none.

A design test compares the contract with every copy of the same major
version and fails on a breaking change (API-005, ADR-0153). A copy is
never changed once its release is out.
