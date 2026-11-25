# Engineering contribution workflow

Use a scoped issue, short-lived feature branch, small reviewable changes, automated checks and a pull request. Keep main releasable. Changes to rule semantics, evidence, permissions, model policy or database schema require an architecture decision or recorded design review and corresponding regression tests. Never commit secrets, private customer data, unapproved third-party code or local runtime files. Use synthetic test fixtures. Do not deploy or migrate a customer environment without its approved release procedure.
