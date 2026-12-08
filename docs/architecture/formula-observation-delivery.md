# Formula observation delivery (#639)

`formula-recognizer` has an optional delivery adapter for **already retained**
`math.recognize@1` outcomes. `RunPorts.formula_recognition_delivery` defaults
to `None`. The service does not configure this port: existing runs keep their
legacy enrichment behavior. This change does not enable durable submission
or change output-contract observation/enforcement settings.

An explicitly supplied `FormulaRecognitionDelivery` port provides two
synchronous methods, called on the handler's worker thread:

- `read(obligation_id)` returns a sequence of `RetainedOperationOutcome`
  values without consuming them. Each contains the original `CallBinding`
  and observed outcome mapping, plus an HTTP attempt and plan binding only
  when retained. The host owns authorization and the source of these values.
- `deliver(observation)` receives a validated `CorrelatedObservation`. This
  sink must only expose data; it must not submit work, acknowledge logical
  consumption, apply an effect or update workflow/progress.

The adapter requires `RunPorts.operations` to expose the existing
`lookup_call` journal read port. It uses `deliver_operation_outcome`, which
uses `operation_call_binding` and `deliver_correlated_observation` to check
the original operation, verified authority and sealed command/context.
It creates no journal, identity, remote submission or attempt. The journal
is read again at the final delivery boundary.

The owner reader validates the typed outcome and LaTeX payload/reference.
Missing or inconclusive correlation raises `CallCorrelationUnavailable`;
conflicting bindings raise `ObservationBindingMismatch`; invalid owner
contracts raise `ObservationContractError`. These errors propagate without
falling through to legacy enrichment or authorizing another operation.

Successful delivery, including an empty read, returns
`MethodResult(success=False, validated=False)` with a pending-consumption
message. It does not satisfy an obligation, change formula content, update
progress/checkpoints or classify a logical attempt. The existing executor
has not been extended with a new observation-consumption policy; this
isolated adapter is not an activation of that policy.

Replays preserve the original call/context even after a manifest revision or
plan replacement. A repeated outcome can be delivered again. Different valid
results for the same correlated call are also delivered as data: #640 owns
replay/conflict decisions, S1–S5, authorized commitment, effects and progress.
The adapter does not validate new consumption against the current manifest.
If a later item or sink fails, earlier observations may already have been
exposed; this is read-only delivery, not atomic logical commitment.

`tests/test_formula_recognition_delivery.py` exercises the planned handler
with #632 synthetic outcome fixtures and the real existing Core journal.
Its restart/replay evidence recreates the in-process registry while retaining
the journal. It does not qualify Toolbox persistence, provider execution,
end-to-end recovery, shared acceptance gates or default enablement.
