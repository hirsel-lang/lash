-------------------------------- MODULE Plan --------------------------------
(***************************************************************************)
(* One ChatGPT plan model effect in Lash, from the sealed effect to the    *)
(* tool calls derived from its committed answer.                           *)
(*                                                                         *)
(* The model effect follows harness/plan_model.hirsel move for move: the   *)
(* durable boundaries are the sealed effect, the Runner attempt start,     *)
(* the fenced settlement (one charge posting) and the post-commit call     *)
(* derivation.  This spec widens that model in four ways:                  *)
(*                                                                         *)
(*  - the worker reacts only to its own stream; it sees a cancel or lost   *)
(*    fence only when it tries to post or settle, so every late reply      *)
(*    goes through the same fenced settle a live one does;                 *)
(*  - the whole process can crash at any point (at most MaxCrashes times), *)
(*    losing all volatile worker state; Recover is the reopen transaction, *)
(*    so crashes land before the attempt, between attempt and charge,     *)
(*    between charge/commit and derivation, and around tool dispatch;      *)
(*  - an acknowledged-lost settle is retried by the worker and must be     *)
(*    absorbed without a second posting;                                   *)
(*  - derivation opens the committed calls: a Gated call is held for the   *)
(*    run's caller (harness/turn.hirsel decide: first decision wins, a     *)
(*    decision at or after expiry lapses, cancel revokes the hold), and    *)
(*    every call runs at most once (repeat Once: a dispatched call found   *)
(*    on reopen is doubted, never re-run).                                 *)
(***************************************************************************)
EXTENDS Naturals

CONSTANTS
    Reserve,     \* configured reservation for the plan effect (PLAN_RESERVE)
    MaxCrashes,  \* bound on whole-process crashes in one behaviour
    Calls,       \* function calls the committed answer carries
    Gated        \* calls a gate holds for approval

ASSUME Reserve \in Nat /\ MaxCrashes \in Nat /\ Gated \subseteq Calls

\* OpenAI Responses reports cached input and reasoning output as subtotals of
\* input and output tokens; only input + output is charged.
CompleteTokens == 10 + 5
FailTokens == 120 + 45

Durables == {"Sealed", "Attempted", "Cancelled", "Refused", "Failed",
             "Doubted", "Committed", "Derived"}
Outcomes == {"None", "NoGrant", "AdmissionFree", "LimitMeasured",
             "FailUnknown", "CompleteMeasured", "CompleteUnknown"}
Workers == {"Idle", "Authorizing", "Authorized", "Posted", "SawCall",
            "Ready", "LostAck", "Down"}
Charges == {"Pending", "Free", "Measured", "Unknown"}
Phases == {"None", "Held", "Pending", "Dispatched", "Done", "Denied",
           "Doubted", "Cancelled"}
Holds == {"None", "Open", "Approved", "Declined", "Expired", "Revoked"}
ToolWorkers == {"Idle", "Calling", "Returned"}

VARIABLES
    reserveCfg, durable, worker, outcome, attempts, posts, sawCall,
    reserved, known, unresolved, unknownSpend, chargeKind, chargePostings,
    published, callsDerived, paused, cancelSeen, cancelAfterCommit,
    reopened, staleReplies, crashes, runCancelled,
    phase, hold, overdue, execs, tw

charge == <<reserved, known, unresolved, unknownSpend, chargeKind, chargePostings>>
flags == <<published, callsDerived, paused, cancelSeen, cancelAfterCommit,
           reopened, staleReplies, crashes, runCancelled>>
tools == <<phase, hold, overdue, execs, tw>>
vars == <<reserveCfg, durable, worker, outcome, attempts, posts, sawCall,
          charge, flags, tools>>

-----------------------------------------------------------------------------
(* Charge postings.  Exactly one per effect, each releasing the whole       *)
(* reservation.                                                            *)

PostFree ==
    /\ reserved' = 0 /\ known' = 0 /\ unresolved' = 0
    /\ unknownSpend' = FALSE /\ chargeKind' = "Free"
    /\ chargePostings' = chargePostings + 1

PostMeasured(t) ==
    /\ reserved' = 0 /\ known' = t /\ unresolved' = 0
    /\ unknownSpend' = FALSE /\ chargeKind' = "Measured"
    /\ chargePostings' = chargePostings + 1

PostUnknown ==
    /\ reserved' = 0 /\ known' = 0 /\ unresolved' = reserveCfg
    /\ unknownSpend' = TRUE /\ chargeKind' = "Unknown"
    /\ chargePostings' = chargePostings + 1

DerivedPhase(c) == IF c \in Gated THEN "Held" ELSE "Pending"
DerivedHold(c) == IF c \in Gated THEN "Open" ELSE "None"

-----------------------------------------------------------------------------
Init ==
    /\ reserveCfg \in {Reserve, 0}
    /\ durable = "Sealed"
    /\ worker = "Idle"
    /\ outcome = "None"
    /\ attempts = 0 /\ posts = 0 /\ sawCall = FALSE
    /\ reserved = reserveCfg /\ known = 0 /\ unresolved = 0
    /\ unknownSpend = FALSE /\ chargeKind = "Pending" /\ chargePostings = 0
    /\ published = FALSE /\ callsDerived = FALSE /\ paused = FALSE
    /\ cancelSeen = FALSE /\ cancelAfterCommit = FALSE /\ reopened = FALSE
    /\ staleReplies = 0 /\ crashes = 0 /\ runCancelled = FALSE
    /\ phase = [c \in Calls |-> "None"]
    /\ hold = [c \in Calls |-> "None"]
    /\ overdue = [c \in Calls |-> FALSE]
    /\ execs = [c \in Calls |-> 0]
    /\ tw = [c \in Calls |-> "Idle"]

-----------------------------------------------------------------------------
(* Durable transactions driven by the client and the Runner.               *)

CancelBeforeStart ==
    /\ durable = "Sealed"
    /\ durable' = "Cancelled"
    /\ cancelSeen' = TRUE
    /\ PostFree
    /\ UNCHANGED <<reserveCfg, worker, outcome, attempts, posts, sawCall,
                   published, callsDerived, paused, cancelAfterCommit,
                   reopened, staleReplies, crashes, runCancelled, tools>>

StartAttempt ==
    /\ durable = "Sealed"
    /\ worker = "Idle"
    /\ durable' = "Attempted"
    /\ attempts' = attempts + 1
    /\ worker' = "Authorizing"
    /\ UNCHANGED <<reserveCfg, outcome, posts, sawCall, charge, flags, tools>>

\* A client cancel, or the Runner's attempt fence expiring, while the worker
\* may still be running.  Either way the worker's later reply is stale.
CancelActive ==
    /\ durable = "Attempted"
    /\ durable' = "Cancelled"
    /\ cancelSeen' = TRUE
    /\ PostUnknown
    /\ UNCHANGED <<reserveCfg, worker, outcome, attempts, posts, sawCall,
                   published, callsDerived, paused, cancelAfterCommit,
                   reopened, staleReplies, crashes, runCancelled, tools>>

ExpireFence ==
    /\ durable = "Attempted"
    /\ durable' = "Doubted"
    /\ PostUnknown
    /\ UNCHANGED <<reserveCfg, worker, outcome, attempts, posts, sawCall,
                   flags, tools>>

DeriveCalls ==
    /\ durable = "Committed"
    /\ ~cancelAfterCommit
    /\ worker = "Idle"
    /\ durable' = "Derived"
    /\ callsDerived' = TRUE
    /\ phase' = [c \in Calls |-> DerivedPhase(c)]
    /\ hold' = [c \in Calls |-> DerivedHold(c)]
    /\ UNCHANGED <<reserveCfg, worker, outcome, attempts, posts, sawCall,
                   charge, published, paused, cancelSeen, cancelAfterCommit,
                   reopened, staleReplies, crashes, runCancelled,
                   overdue, execs, tw>>

\* Completion won the fence; a cancel arriving before derivation keeps the
\* published answer and derives nothing.
CancelAfterCommit ==
    /\ durable = "Committed"
    /\ ~cancelAfterCommit
    /\ cancelSeen' = TRUE
    /\ cancelAfterCommit' = TRUE
    /\ UNCHANGED <<reserveCfg, durable, worker, outcome, attempts, posts,
                   sawCall, charge, published, callsDerived, paused, reopened,
                   staleReplies, crashes, runCancelled, tools>>

-----------------------------------------------------------------------------
(* The streaming worker.  Its progress is local until it posts or settles. *)

WorkerStep(from, to, out) ==
    /\ worker = from
    /\ worker' = to
    /\ outcome' = out
    /\ UNCHANGED <<reserveCfg, durable, attempts, posts, sawCall, charge,
                   flags, tools>>

GrantAccess == WorkerStep("Authorizing", "Authorized", "None")
DenyAccess == WorkerStep("Authorizing", "Ready", "NoGrant")
AdmissionRejectFree == WorkerStep("Posted", "Ready", "AdmissionFree")
ExpirePostDispatch == WorkerStep("Posted", "Ready", "FailUnknown")
StreamEnd ==
    \E o \in {"CompleteMeasured", "CompleteUnknown", "LimitMeasured",
              "FailUnknown"} : WorkerStep("SawCall", "Ready", o)

RecvCallItem ==
    /\ worker = "Posted"
    /\ worker' = "SawCall"
    /\ sawCall' = TRUE
    /\ UNCHANGED <<reserveCfg, durable, outcome, attempts, posts, charge,
                   flags, tools>>

\* The single POST.  The worker checks the attempt fence first.
SendPost ==
    /\ worker = "Authorized"
    /\ durable = "Attempted"
    /\ posts' = posts + 1
    /\ worker' = "Posted"
    /\ UNCHANGED <<reserveCfg, durable, outcome, attempts, sawCall, charge,
                   flags, tools>>

FenceAbort ==
    /\ worker \in {"Authorizing", "Authorized"}
    /\ durable # "Attempted"
    /\ worker' = "Idle"
    /\ outcome' = "None"
    /\ UNCHANGED <<reserveCfg, durable, attempts, posts, sawCall, charge,
                   flags, tools>>

\* The settle transaction for outcome o, run while the attempt still holds
\* the fence.
Commit(o, lostAck) ==
    /\ worker' = IF lostAck THEN "LostAck" ELSE "Idle"
    /\ outcome' = IF lostAck THEN o ELSE "None"
    /\ CASE o \in {"NoGrant", "AdmissionFree"} ->
              /\ durable' = "Refused" /\ PostFree
              /\ UNCHANGED <<published, paused>>
         [] o = "LimitMeasured" ->
              /\ durable' = "Failed" /\ PostMeasured(FailTokens)
              /\ paused' = TRUE /\ UNCHANGED published
         [] o = "FailUnknown" ->
              /\ durable' = "Failed" /\ PostUnknown
              /\ UNCHANGED <<published, paused>>
         [] o = "CompleteMeasured" ->
              /\ durable' = "Committed" /\ PostMeasured(CompleteTokens)
              /\ published' = TRUE /\ UNCHANGED paused
         [] o = "CompleteUnknown" ->
              /\ durable' = "Committed" /\ PostUnknown
              /\ published' = TRUE /\ UNCHANGED paused
    /\ UNCHANGED <<reserveCfg, attempts, posts, sawCall, callsDerived,
                   cancelSeen, cancelAfterCommit, reopened, staleReplies,
                   crashes, runCancelled, tools>>

\* A reply that lost the fence (cancel, expiry, or a settle already filed)
\* is acknowledged and changes nothing but the stale count.
StaleReply ==
    /\ staleReplies' = staleReplies + 1
    /\ worker' = "Idle"
    /\ outcome' = "None"
    /\ UNCHANGED <<reserveCfg, durable, attempts, posts, sawCall, charge,
                   published, callsDerived, paused, cancelSeen,
                   cancelAfterCommit, reopened, crashes, runCancelled, tools>>

Settle(lostAck) ==
    /\ worker = "Ready"
    /\ IF durable = "Attempted" THEN Commit(outcome, lostAck) ELSE StaleReply

\* The worker never saw its settle acknowledged and sends it again.
RetrySettle ==
    /\ worker = "LostAck"
    /\ IF durable = "Attempted" THEN Commit(outcome, FALSE) ELSE StaleReply

-----------------------------------------------------------------------------
(* Process crash and the reopen transaction.                               *)

Crash ==
    /\ worker # "Down"
    /\ crashes < MaxCrashes
    /\ crashes' = crashes + 1
    /\ worker' = "Down"
    /\ outcome' = "None"
    /\ tw' = [c \in Calls |-> "Idle"]
    /\ UNCHANGED <<reserveCfg, durable, attempts, posts, sawCall, charge,
                   published, callsDerived, paused, cancelSeen,
                   cancelAfterCommit, reopened, staleReplies, runCancelled,
                   phase, hold, overdue, execs>>

\* Reopen: a started attempt with no settlement is doubted (repeat Once:
\* never resent); a committed answer is derived; a dispatched call is
\* doubted (never re-run).
Recover ==
    /\ worker = "Down"
    /\ worker' = "Idle"
    /\ CASE durable = "Attempted" ->
              /\ durable' = "Doubted" /\ reopened' = TRUE /\ PostUnknown
              /\ UNCHANGED <<callsDerived, phase, hold>>
         [] durable = "Committed" /\ ~cancelAfterCommit ->
              /\ durable' = "Derived" /\ reopened' = TRUE
              /\ callsDerived' = TRUE
              /\ phase' = [c \in Calls |-> DerivedPhase(c)]
              /\ hold' = [c \in Calls |-> DerivedHold(c)]
              /\ UNCHANGED charge
         [] OTHER ->
              /\ phase' = [c \in Calls |->
                             IF phase[c] = "Dispatched" THEN "Doubted"
                             ELSE phase[c]]
              /\ UNCHANGED <<durable, reopened, charge, callsDerived, hold>>
    /\ UNCHANGED <<reserveCfg, outcome, attempts, posts, sawCall, published,
                   paused, cancelSeen, cancelAfterCommit, staleReplies,
                   crashes, runCancelled, overdue, execs, tw>>

-----------------------------------------------------------------------------
(* Derived calls: approval holds and at-most-once execution.               *)

ModelUnchanged ==
    UNCHANGED <<reserveCfg, durable, worker, outcome, attempts, posts,
                sawCall, charge, flags>>

\* The hold's expiry has passed; the timer has not necessarily run.
Tick(c) ==
    /\ hold[c] = "Open"
    /\ ~overdue[c]
    /\ overdue' = [overdue EXCEPT ![c] = TRUE]
    /\ ModelUnchanged
    /\ UNCHANGED <<phase, hold, execs, tw>>

Lapse(c) ==
    /\ hold' = [hold EXCEPT ![c] = "Expired"]
    /\ phase' = [phase EXCEPT ![c] = "Denied"]

DecisionOpen(c) == phase[c] = "Held" /\ hold[c] = "Open"

\* The run's caller decides with the held key.  A repeat of a recorded
\* decision, a conflicting one, or one on an expired or revoked hold
\* changes nothing, so only the open case is a step.
Decide(c, allow) ==
    /\ DecisionOpen(c)
    /\ IF overdue[c]
         THEN Lapse(c)
         ELSE /\ hold' = [hold EXCEPT ![c] = IF allow THEN "Approved" ELSE "Declined"]
              /\ phase' = [phase EXCEPT ![c] = IF allow THEN "Pending" ELSE "Denied"]
    /\ ModelUnchanged
    /\ UNCHANGED <<overdue, execs, tw>>

ExpireHold(c) ==
    /\ hold[c] = "Open"
    /\ overdue[c]
    /\ Lapse(c)
    /\ ModelUnchanged
    /\ UNCHANGED <<overdue, execs, tw>>

\* Cancelling the run revokes open holds and calls not yet dispatched; a
\* dispatched call has already left and settles normally.
CancelRun ==
    /\ durable = "Derived"
    /\ ~runCancelled
    /\ runCancelled' = TRUE
    /\ cancelSeen' = TRUE
    /\ hold' = [c \in Calls |-> IF hold[c] = "Open" THEN "Revoked" ELSE hold[c]]
    /\ phase' = [c \in Calls |->
                   IF phase[c] \in {"Held", "Pending"} THEN "Cancelled"
                   ELSE phase[c]]
    /\ UNCHANGED <<reserveCfg, durable, worker, outcome, attempts, posts,
                   sawCall, charge, published, callsDerived, paused,
                   cancelAfterCommit, reopened, staleReplies, crashes,
                   overdue, execs, tw>>

\* Dispatch is a durable commit before the outside call.
BeginCall(c) ==
    /\ worker # "Down"
    /\ phase[c] = "Pending"
    /\ tw[c] = "Idle"
    /\ phase' = [phase EXCEPT ![c] = "Dispatched"]
    /\ tw' = [tw EXCEPT ![c] = "Calling"]
    /\ ModelUnchanged
    /\ UNCHANGED <<hold, overdue, execs>>

RunCall(c) ==
    /\ tw[c] = "Calling"
    /\ execs' = [execs EXCEPT ![c] = @ + 1]
    /\ tw' = [tw EXCEPT ![c] = "Returned"]
    /\ ModelUnchanged
    /\ UNCHANGED <<phase, hold, overdue>>

FinishCall(c) ==
    /\ tw[c] = "Returned"
    /\ phase[c] = "Dispatched"
    /\ phase' = [phase EXCEPT ![c] = "Done"]
    /\ tw' = [tw EXCEPT ![c] = "Idle"]
    /\ ModelUnchanged
    /\ UNCHANGED <<hold, overdue, execs>>

-----------------------------------------------------------------------------
ModelTerminal ==
    /\ worker = "Idle"
    /\ chargePostings = 1
    /\ reserved = 0
    /\ \/ durable \in {"Cancelled", "Refused", "Failed", "Doubted", "Derived"}
       \/ durable = "Committed" /\ cancelAfterCommit

ToolsTerminal ==
    \A c \in Calls :
        /\ phase[c] \in {"None", "Done", "Denied", "Doubted", "Cancelled"}
        /\ tw[c] = "Idle"

Terminal == ModelTerminal /\ ToolsTerminal

\* Settled behaviours stutter; any other state without a successor is a
\* deadlock TLC reports.
Settled == Terminal /\ UNCHANGED vars

Next ==
    \/ CancelBeforeStart \/ StartAttempt \/ CancelActive \/ ExpireFence
    \/ DeriveCalls \/ CancelAfterCommit
    \/ GrantAccess \/ DenyAccess \/ SendPost \/ FenceAbort
    \/ AdmissionRejectFree \/ RecvCallItem \/ ExpirePostDispatch \/ StreamEnd
    \/ Settle(FALSE) \/ Settle(TRUE) \/ RetrySettle
    \/ Crash \/ Recover
    \/ CancelRun
    \/ \E c \in Calls :
          \/ Tick(c) \/ ExpireHold(c) \/ BeginCall(c) \/ RunCall(c)
          \/ FinishCall(c)
          \/ \E allow \in BOOLEAN : Decide(c, allow)
    \/ Settled

Spec == Init /\ [][Next]_vars /\ WF_vars(Next)

-----------------------------------------------------------------------------
(* Safety: state invariants.                                               *)

InvType ==
    /\ reserveCfg \in {Reserve, 0}
    /\ durable \in Durables /\ worker \in Workers /\ outcome \in Outcomes
    /\ attempts \in Nat /\ posts \in Nat /\ sawCall \in BOOLEAN
    /\ reserved \in Nat /\ known \in Nat /\ unresolved \in Nat
    /\ unknownSpend \in BOOLEAN /\ chargeKind \in Charges
    /\ chargePostings \in Nat
    /\ staleReplies \in Nat /\ crashes \in 0..MaxCrashes
    /\ phase \in [Calls -> Phases] /\ hold \in [Calls -> Holds]
    /\ overdue \in [Calls -> BOOLEAN] /\ execs \in [Calls -> Nat]
    /\ tw \in [Calls -> ToolWorkers]

\* At most one attempt and one POST, and a call item only after the POST.
InvSingleSend ==
    /\ attempts <= 1
    /\ posts <= 1
    /\ posts <= attempts
    /\ sawCall => posts = 1

\* One charge posting, made exactly when the effect leaves Sealed/Attempted,
\* releasing the whole reservation into one settled shape.
InvOneCharge ==
    /\ chargePostings <= 1
    /\ chargePostings = 0 =>
         /\ reserved = reserveCfg /\ known = 0 /\ unresolved = 0
         /\ ~unknownSpend /\ chargeKind = "Pending"
         /\ durable \in {"Sealed", "Attempted"}
    /\ chargePostings = 1 =>
         /\ reserved = 0
         /\ durable \notin {"Sealed", "Attempted"}
         /\ CASE chargeKind = "Pending" -> FALSE
              [] chargeKind = "Free" ->
                   known = 0 /\ unresolved = 0 /\ ~unknownSpend
              [] chargeKind = "Measured" ->
                   known \in {CompleteTokens, FailTokens}
                   /\ unresolved = 0 /\ ~unknownSpend
              [] chargeKind = "Unknown" ->
                   known = 0 /\ unresolved = reserveCfg /\ unknownSpend

\* Only a committed completion is published, only a published answer is
\* derived, and every closed durable state has its charge shape.
InvPublication ==
    /\ published =>
         /\ posts = 1 /\ chargePostings = 1
         /\ durable \in {"Committed", "Derived"}
         /\ \/ chargeKind = "Measured" /\ known = CompleteTokens
            \/ chargeKind = "Unknown"
    /\ callsDerived <=> durable = "Derived"
    /\ callsDerived => published
    /\ durable = "Refused" =>
         ~published /\ chargeKind = "Free"
    /\ durable = "Failed" =>
         /\ ~published /\ posts = 1
         /\ \/ chargeKind = "Measured" /\ known = FailTokens
            \/ chargeKind = "Unknown"
    /\ durable = "Doubted" =>
         ~published /\ attempts = 1 /\ chargeKind = "Unknown"
    /\ durable = "Cancelled" =>
         /\ ~published
         /\ \/ attempts = 0 /\ posts = 0 /\ chargeKind = "Free"
            \/ attempts = 1 /\ chargeKind = "Unknown"
    /\ paused => durable = "Failed" /\ posts = 1 /\ ~published

\* A derived call exists only after derivation, runs at most once, runs
\* only from a dispatch, and a gated call runs only when approved.
InvToolSafety ==
    \A c \in Calls :
        /\ callsDerived <=> phase[c] # "None"
        /\ execs[c] <= 1
        /\ execs[c] > 0 => phase[c] \in {"Dispatched", "Done", "Doubted"}
        /\ c \in Gated /\ execs[c] > 0 => hold[c] = "Approved"
        /\ c \notin Gated => hold[c] = "None"
        /\ phase[c] = "Held" <=> hold[c] = "Open"
        /\ phase[c] = "Cancelled" => runCancelled

-----------------------------------------------------------------------------
(* Safety: step properties.                                                *)

\* Counters only grow, flags only set, and a published answer is never
\* retracted.
PropMonotone ==
    [][ /\ reserveCfg' = reserveCfg
        /\ attempts' >= attempts /\ posts' >= posts
        /\ chargePostings' >= chargePostings
        /\ staleReplies' >= staleReplies /\ crashes' >= crashes
        /\ sawCall => sawCall'
        /\ published => published'
        /\ callsDerived => callsDerived'
        /\ \A c \in Calls : execs'[c] >= execs[c]
      ]_vars

\* An attempt starts only from the sealed effect, and the POST leaves only
\* while the attempt holds the fence.
PropFencedSend ==
    [][ /\ attempts' > attempts => durable = "Sealed"
        /\ posts' > posts =>
             durable = "Attempted" /\ durable' = "Attempted"
             /\ chargePostings' = 0
      ]_vars

\* Once posted, the charge never changes: no stale, late or repeated reply
\* adds or rewrites spend.
PropChargeImmutable ==
    [][ chargePostings > 0 => charge' = charge ]_vars

\* Derivation happens once, from a committed and published answer that no
\* cancel reached, with no new attempt or POST.
PropDeriveAfterCommit ==
    [][ ~callsDerived /\ callsDerived' =>
          /\ durable = "Committed" /\ published /\ ~cancelAfterCommit
          /\ posts' = posts /\ attempts' = attempts
      ]_vars

\* The first decision on a hold is final.
PropDecisionFinal ==
    [][ \A c \in Calls :
          hold[c] \in {"Approved", "Declined", "Expired", "Revoked"}
            => hold'[c] = hold[c]
      ]_vars

\* No approval is recorded at or after the hold's expiry.
PropNoLateApproval ==
    [][ \A c \in Calls :
          hold'[c] = "Approved" /\ hold[c] # "Approved" => ~overdue[c]
      ]_vars

-----------------------------------------------------------------------------
(* Liveness: every behaviour ends settled.                                 *)

LiveSettles == <>[]Terminal

-----------------------------------------------------------------------------
(* Reachability witnesses.  check_tla.py requires TLC to find a behaviour  *)
(* reaching each one; an unreachable witness fails the check.              *)

Gate == CHOOSE c \in Gated : TRUE
Free == CHOOSE c \in Calls \ Gated : TRUE

WitnessCancelBeforeStart ==
    Terminal /\ durable = "Cancelled" /\ attempts = 0 /\ posts = 0
    /\ chargeKind = "Free" /\ ~published

WitnessAccessDeniedFree ==
    Terminal /\ durable = "Refused" /\ attempts = 1 /\ posts = 0
    /\ chargeKind = "Free"

WitnessCrashBeforeAccessReply ==
    Terminal /\ durable = "Doubted" /\ attempts = 1 /\ posts = 0
    /\ reopened /\ chargeKind = "Unknown" /\ unknownSpend

WitnessCancelBeforePost ==
    Terminal /\ durable = "Cancelled" /\ attempts = 1 /\ posts = 0
    /\ chargeKind = "Unknown" /\ unknownSpend

WitnessAdmissionRejectFree ==
    Terminal /\ durable = "Refused" /\ posts = 1 /\ chargeKind = "Free"

WitnessCrashAfterPost ==
    Terminal /\ durable = "Doubted" /\ posts = 1 /\ ~sawCall /\ reopened
    /\ chargeKind = "Unknown"

WitnessCrashAfterCallItem ==
    Terminal /\ durable = "Doubted" /\ posts = 1 /\ sawCall /\ reopened
    /\ chargeKind = "Unknown" /\ ~published

WitnessFailAfterOutputMeasured ==
    Terminal /\ durable = "Failed" /\ sawCall /\ chargeKind = "Measured"
    /\ known = FailTokens /\ paused /\ ~published

WitnessCompleteMeasuredDerived ==
    Terminal /\ durable = "Derived" /\ chargeKind = "Measured"
    /\ known = CompleteTokens /\ ~reopened /\ ~cancelSeen

WitnessCompleteWithoutUsage ==
    Terminal /\ durable = "Derived" /\ chargeKind = "Unknown"
    /\ unknownSpend /\ known = 0 /\ reserveCfg = Reserve

WitnessZeroReserveUnknownSpend ==
    Terminal /\ reserveCfg = 0 /\ callsDerived /\ chargeKind = "Unknown"
    /\ unknownSpend /\ unresolved = 0 /\ known = 0

WitnessCancelAfterCommit ==
    Terminal /\ durable = "Committed" /\ published /\ cancelAfterCommit
    /\ ~callsDerived

WitnessRecoverDerivesAfterCommit ==
    Terminal /\ durable = "Derived" /\ reopened /\ crashes >= 1

WitnessLostAckRetried ==
    Terminal /\ durable = "Derived" /\ staleReplies = 1 /\ ~reopened

WitnessTwoCrashesSettle ==
    Terminal /\ crashes = MaxCrashes /\ MaxCrashes >= 2
    /\ durable = "Derived" /\ \A c \in Calls : phase[c] = "Done"

WitnessApprovedRuns ==
    Terminal /\ hold[Gate] = "Approved" /\ phase[Gate] = "Done"
    /\ execs[Gate] = 1 /\ execs[Free] = 1

WitnessDeclinedNeverRuns ==
    Terminal /\ hold[Gate] = "Declined" /\ phase[Gate] = "Denied"
    /\ execs[Gate] = 0

WitnessCancelRevokesHold ==
    Terminal /\ hold[Gate] = "Revoked" /\ phase[Gate] = "Cancelled"

WitnessDispatchedCallOutlivesCancel ==
    Terminal /\ runCancelled /\ phase[Free] = "Done" /\ execs[Free] = 1

WitnessCrashBeforeToolCall ==
    Terminal /\ phase[Free] = "Doubted" /\ execs[Free] = 0

WitnessCrashAfterToolCall ==
    Terminal /\ phase[Free] = "Doubted" /\ execs[Free] = 1

\* Step witnesses: TLC must find a step satisfying each.

StepStaleCompletionAfterCancel ==
    /\ worker = "Ready" /\ outcome = "CompleteMeasured"
    /\ durable = "Cancelled" /\ posts = 1
    /\ Settle(FALSE)

StepStaleCompletionAfterExpiry ==
    /\ worker = "Ready" /\ outcome = "CompleteMeasured"
    /\ durable = "Doubted" /\ ~reopened
    /\ Settle(FALSE)

StepFenceAbortBeforePost ==
    /\ worker = "Authorized" /\ FenceAbort

StepLateDecisionLapses ==
    \E c \in Calls, allow \in BOOLEAN :
        Decide(c, allow) /\ overdue[c] /\ hold'[c] = "Expired"

StepTimerLapses ==
    \E c \in Calls : ExpireHold(c)
=============================================================================
