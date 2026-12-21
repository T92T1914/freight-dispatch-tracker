# Requirement traceability

This list links each requirement in the software requirements specification to the code and tests that cover it in this prototype. Run every test with `python manage.py test`.

Status means:

- **Built**: the pages and the logic exist, and the tests below cover the acceptance check.
- **Service only**: the rule is enforced in `shipments/services.py` and tested, but there is no page for it yet.
- **Partly built**: some of the acceptance check is covered, and the rest is named in the notes.
- **Not started**: planned for a later milestone.

Test names are written as `file::class.test`.

## Functional requirements

| ID | Requirement | Status | Tests and notes |
| --- | --- | --- | --- |
| FR1 | Sign in and sign out | Built | `shipments/tests.py::SignInTests` (all seven tests), `accounts/tests.py::AccountTests.test_home_sends_each_role_to_its_own_list` |
| FR2 | Create driver accounts | Not started | Username rules are in the model already: `accounts/tests.py::AccountTests.test_username_rules` and `test_username_is_stored_lowercase_and_display_name_trimmed`. Accounts come from `seed_demo` for now. |
| FR3 | Deactivate driver accounts | Partly built | An inactive account can't sign in or save: `shipments/tests.py::SignInTests.test_inactive_account_cannot_sign_in`, `shipments/test_services.py::DriverActionTests.test_unknown_shipment_and_inactive_driver_are_refused`. No deactivation page yet. |
| FR4 | Enforce permissions on the server | Partly built | `SignInTests.test_pages_need_a_signed_in_user`, `DriverPageTests.test_other_shipments_are_not_found`, `test_dispatcher_pages_are_forbidden`, `test_posting_to_another_drivers_shipment_is_not_found`, `DispatcherPageTests.test_dispatcher_cannot_use_driver_pages`, `test_services.py::CreateAndAssignTests.test_driver_cannot_create_or_assign`, `DriverActionTests.test_access_is_checked_before_a_retry_is_answered`. Losing access after reassignment waits on FR9. |
| FR5 | Create validated shipments | Service only | `CreateAndAssignTests.test_create_normalizes_number_and_records_event`, `test_delivery_before_pickup_is_refused`, `test_duplicate_number_is_refused` |
| FR6 | Find shipment records | Partly built | Ordering and 25 per page: `DriverPageTests.test_list_pages_hold_25_in_delivery_order`. Search is not built. |
| FR7 | Correct shipment fields | Not started | |
| FR8 | Assign an unassigned shipment | Service only | `CreateAndAssignTests.test_assignment_bumps_version_and_records_driver`, `test_second_assignment_and_inactive_driver_are_refused` |
| FR9 | Reassign an undelivered shipment | Not started | |
| FR10 | Display driver assignments | Built | `DriverPageTests.test_list_shows_only_my_shipments`, `test_list_shows_pickup_and_delivery_times`, `test_list_pages_hold_25_in_delivery_order`, `test_driver_with_nothing_assigned_sees_empty_state` |
| FR11 | Display shipment details | Built | `DriverPageTests.test_detail_shows_history_in_order_and_one_next_step`, `test_other_shipments_are_not_found`, `test_address_that_cannot_be_a_shipment_number_is_not_found`, `test_lowercase_shipment_number_still_opens`, `DispatcherPageTests.test_dispatcher_sees_detail_without_update_forms` |
| FR12 | Record pickup | Built | `test_rules.py::ProgressTransitionTests.test_each_step_moves_forward_once`, `test_skipping_or_going_back_is_refused`, `DriverActionTests.test_pickup_changes_status_and_writes_history_and_token`, `DriverPageTests.test_pickup_saves_and_redirects`, `test_posting_to_another_drivers_shipment_is_not_found` |
| FR13 | Record transit | Built | `ProgressTransitionTests.test_each_step_moves_forward_once`, `test_skipping_or_going_back_is_refused`, `DriverActionTests.test_full_lifecycle` |
| FR14 | Record delivery | Built | `ProgressTransitionTests.test_skipping_or_going_back_is_refused` (includes a second delivery), `DriverActionTests.test_full_lifecycle`, `test_refused_step_writes_nothing`, `DriverPageTests.test_refused_step_shows_the_rule` |
| FR15 | Report a delay | Built | `test_rules.py::DelayReportTests` (all five tests), `DriverActionTests.test_delay_keeps_status_and_saves_trimmed_note`, `DriverPageTests.test_blank_delay_note_is_refused`, `test_delay_note_with_a_null_character_is_refused`, `test_delay_note_is_escaped` |
| FR16 | Preserve shipment history | Built | `test_services.py::AppendOnlyHistoryTests` (all four tests), `DriverActionTests.test_full_lifecycle`, `DriverPageTests.test_detail_shows_history_in_order_and_one_next_step`, `DispatcherPageTests.test_times_show_in_central_time_on_both_sides_of_dst`. Correction events and deactivated actors wait on FR7 and FR3. |
| FR17 | Detect conflicting updates | Built | `DriverActionTests.test_stale_version_is_a_conflict_and_writes_nothing`, `DriverPageTests.test_stale_form_gets_a_conflict_page`, `test_conflict_page_keeps_the_typed_delay_note`, `test_concurrency.py::ConcurrentSaveTests.test_two_different_saves_from_one_version_one_wins_one_conflicts` |
| FR18 | Commit saves and handle retries | Built | `DriverActionTests.test_failure_after_history_insert_rolls_back_the_whole_change`, `test_retry_with_same_token_returns_the_saved_result`, `test_retry_is_recognized_before_the_version_check`, `test_token_reused_for_a_different_change_is_refused`, `DriverPageTests.test_database_failure_shows_a_visible_error_and_saves_nothing`, `test_double_submit_saves_once`, `ConcurrentSaveTests.test_same_submission_twice_at_once_saves_once`, `test_one_token_on_two_shipments_at_once_saves_only_one` |
| FR19 | Filter the dashboard | Not started | |
| FR20 | Show overdue status and data freshness | Not started | The driver and dispatcher lists already show each shipment's latest update time. |

## Nonfunctional requirements

| ID | Requirement | Status | Evidence and notes |
| --- | --- | --- | --- |
| NFR1 | Performance and concurrency | Not measured | The concurrency tests check correctness, not speed. The load test comes with acceptance testing. |
| NFR2 | Reliability and persistence | Partly built | Rollback is tested by `test_failure_after_history_insert_rolls_back_the_whole_change`. A database that doesn't answer, the outage page, the health check and the crash log are tested by `config/tests.py::DatabaseOutageTests` and `CrashLogTests`. The restart checks and the 100 case run are not done. |
| NFR3 | Password security | Partly built | `accounts/tests.py::AccountTests.test_password_policy` covers the 12 character minimum, the common password check and hashing. Checking logs for plaintext passwords is not done. |
| NFR4 | Session and request security | Partly built | `SignInTests.test_session_cookie_is_http_only_lax_and_lasts_30_minutes`, `test_session_expires_after_30_minutes_without_activity`, `test_old_session_cookie_is_dead_after_logout`, `DriverPageTests.test_csrf_token_is_required`, `config/tests.py::HttpsProxyTests` (all four tests, with a proxy's headers and no real proxy). Secure cookies turn on whenever debug is off, but there is no HTTPS deployment to inspect yet. |
| NFR5 | Backup and recovery | Not started | |
| NFR6 | Mobile usability | Partly built | Checked in headless Chrome at 360 and 390 CSS pixels: no sideways scrolling and every button at least 44 pixels tall. Not yet checked on a physical phone. |
| NFR7 | Accessibility | Not measured | Fields have labels and errors are written out in text. Keyboard and contrast checks come with acceptance testing. |
| NFR8 | Browser compatibility | Not measured | Only headless Chrome so far. |
| NFR9 | Reproducible installation | Partly built | The README covers versions, settings, migrations, demo data and startup. Setting up the first real dispatcher waits on FR2. A timed clean install has not been done. |
| NFR10 | Maintainability and regression checks | Built for this milestone | One command runs every test, and this file is the traceability list. Removing the row lock from the save service makes two concurrency tests fail. |
