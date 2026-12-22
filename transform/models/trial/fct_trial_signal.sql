-- One row per entry signal of the rules on trial: the same columns, with the same
-- meaning, as fct_signal, but none of these signals was ever sent.
-- Why: the dashboard compares this record with the live one before a rule may
-- be proposed for the digest.

{{ signal_lifecycle(source('signals', 'trial_positions')) }}
