# Requirement traceability

This list links each requirement in the software requirements specification to the code and tests that cover it. Run every test with `python manage.py test`. Two tests in `config/test_traceability.py` fail if this file names a test that doesn't exist or leaves out a functional requirement.

A class name on its own means every test in that class.

## Functional requirements

All 20 are built, and the tests below cover each one's acceptance check.

| ID | Requirement | Where it lives | Tests |
| --- | --- | --- | --- |
| FR1 | Sign in and sign out | `accounts/urls.py`, session settings in `config/settings.py` | `SignInTests`, `test_home_sends_each_role_to_its_own_list` |
| FR2 | Create driver accounts | `accounts/forms.py`, `accounts/views.py::new_driver` | `test_new_driver_can_sign_in`, `test_bad_fields_are_named_and_create_nothing`, `test_username_taken_after_the_form_was_checked`, `test_only_a_dispatcher_can_manage_accounts`, `test_username_rules` |
| FR3 | Deactivate driver accounts | `accounts/views.py::deactivate_driver` | `test_deactivated_driver_is_locked_out_and_the_records_stay`, `test_asking_does_not_deactivate_and_dispatchers_are_not_listed`, `test_inactive_account_cannot_sign_in` |
| FR4 | Enforce permissions on the server | `accounts/permissions.py`, `shipments/views/detail.py::visible_shipment`, access checks in `shipments/services.py` | `DispatcherAccessTests`, `test_pages_need_a_signed_in_user`, `test_other_shipments_are_not_found`, `test_dispatcher_pages_are_forbidden`, `test_dispatcher_cannot_use_driver_pages`, `test_posting_to_another_drivers_shipment_is_not_found`, `test_reassignment_moves_access_to_the_new_driver`, `test_access_is_checked_before_a_retry_is_answered` |
| FR5 | Create validated shipments | `shipments/forms.py::NewShipmentForm`, `services.create_shipment` | `NewShipmentPageTests`, `test_create_normalizes_number_and_records_event`, `test_delivery_before_pickup_is_refused`, `test_duplicate_number_is_refused`, `test_one_number_created_twice_at_once` |
| FR6 | Find shipment records | `shipments/dashboard.py::find_shipments` | `test_blank_search_lists_everything_in_delivery_order`, `test_equal_delivery_times_fall_back_to_the_number`, `test_search_matches_part_of_a_number_or_customer_in_any_case`, `test_no_match_says_so_and_counts_zero`, `test_page_links_keep_the_filters` |
| FR7 | Correct shipment fields | `shipments/forms.py::ShipmentDetailsForm`, `services.correct_shipment` | `CorrectionPageTests`, `CorrectionTests` |
| FR8 | Assign an unassigned shipment | `services.assign_shipment`, `rules.check_assignment` | `test_first_assignment`, `test_only_active_drivers_are_offered_or_accepted`, `test_wrong_kind_of_assignment_is_refused`, `test_assignment_bumps_version_and_records_driver`, `test_second_assignment_and_inactive_driver_are_refused`, `test_two_dispatchers_assign_one_shipment_at_once` |
| FR9 | Reassign an undelivered shipment | `services.reassign_shipment`, `rules.check_reassignment` | `ReassignTests`, `test_reassignment_moves_access_to_the_new_driver`, `test_delivered_shipment_offers_no_driver_form`, `test_driver_update_and_reassignment_at_once` |
| FR10 | Display driver assignments | `shipments/views/driver.py::driver_shipments` | `test_list_shows_only_my_shipments`, `test_list_shows_pickup_and_delivery_times`, `test_list_pages_hold_25_in_delivery_order`, `test_driver_with_nothing_assigned_sees_empty_state` |
| FR11 | Display shipment details | `shipments/views/detail.py` | `test_detail_shows_history_in_order_and_one_next_step`, `test_other_shipments_are_not_found`, `test_unknown_shipments_are_not_found`, `test_address_that_cannot_be_a_shipment_number_is_not_found`, `test_lowercase_shipment_number_still_opens`, `test_dispatcher_sees_detail_without_update_forms` |
| FR12 | Record pickup | `rules.plan_driver_action`, `services.record_driver_action` | `test_each_step_moves_forward_once`, `test_skipping_or_going_back_is_refused`, `test_pickup_changes_status_and_writes_history_and_token`, `test_pickup_saves_and_redirects` |
| FR13 | Record transit | Same as FR12 | `test_each_step_moves_forward_once`, `test_skipping_or_going_back_is_refused`, `test_full_lifecycle` |
| FR14 | Record delivery | Same as FR12 | `test_skipping_or_going_back_is_refused` (includes a second delivery), `test_full_lifecycle`, `test_refused_step_writes_nothing`, `test_refused_step_shows_the_rule` |
| FR15 | Report a delay | Same as FR12 | `DelayReportTests`, `test_delay_keeps_status_and_saves_trimmed_note`, `test_blank_delay_note_is_refused`, `test_delay_note_with_a_null_character_is_refused`, `test_delay_note_is_escaped` |
| FR16 | Preserve shipment history | `HistoryEvent` in `shipments/models.py`, triggers in migration `0002` | `AppendOnlyHistoryTests`, `test_full_lifecycle`, `test_correction_changes_only_what_was_different`, `test_deactivated_driver_is_locked_out_and_the_records_stay`, `test_times_show_in_central_time_on_both_sides_of_dst` |
| FR17 | Detect conflicting updates | `services._change_shipment` | `test_stale_version_is_a_conflict_and_writes_nothing`, `test_stale_form_gets_a_conflict_page`, `test_conflict_page_keeps_the_typed_delay_note`, `test_stale_correction_keeps_what_was_typed_and_stays_stale`, `test_stale_and_repeated_assignments`, `test_two_different_saves_from_one_version_one_wins_one_conflicts` |
| FR18 | Commit saves and handle retries | `services._change_shipment`, `services.create_shipment` | `HundredUpdatesTest`, `test_failure_after_history_insert_rolls_back_the_whole_change`, `test_retry_is_recognized_before_the_version_check`, `test_token_reused_for_a_different_change_is_refused`, `test_repeated_create_returns_the_first_result`, `test_database_failure_shows_a_visible_error_and_saves_nothing`, `test_same_submission_twice_at_once_saves_once`, `test_one_create_form_sent_twice_at_once` |
| FR19 | Filter the dashboard | `shipments/dashboard.py`, `shipments/forms.py::DashboardFilterForm` | `test_totals_cover_every_page`, `test_driver_and_status_filters_combine`, `test_driver_filter_follows_a_reassignment`, `test_days_are_central_time_and_inclusive`, `test_day_filter_across_a_clock_change`, `test_first_day_after_last_day_is_refused`, `test_broken_filters_are_refused_and_not_ignored` |
| FR20 | Show overdue status and data freshness | `rules.is_overdue`, `dashboard.summarize` | `test_late_means_before_now_and_not_delivered`, `test_late_shipments_are_labeled`, `test_delivered_shipment_is_never_late`, `test_page_shows_when_it_was_read_and_each_latest_update` |

The specification also defines how a typed Central Time is read when the clocks change. `CentralTimeTests` and `ClockChangeFormTests` cover the skipped hour in March and the repeated hour in November.

## Nonfunctional requirements

[acceptance.md](acceptance.md) has the measurements, versions and dates behind this table.

| ID | Requirement | Status | Evidence |
| --- | --- | --- | --- |
| NFR1 | Performance and concurrency | Met | `acceptance/load_test.py`, `test_list_does_not_run_a_query_per_shipment` |
| NFR2 | Reliability and persistence | Met | `HundredUpdatesTest`, `DatabaseOutageTests`, `CrashLogTests` and the restart check |
| NFR3 | Password security | Met | `test_password_policy`, `test_bad_fields_are_named_and_create_nothing` and a search of the server log |
| NFR4 | Session and request security | Met on one computer | `test_session_expires_after_30_minutes_without_activity`, `test_old_session_cookie_is_dead_after_logout`, `test_csrf_token_is_required`, `HttpsProxyTests` and a run behind a local HTTPS proxy. It hasn't been hosted, so there is no public address to inspect. |
| NFR5 | Backup and recovery | Met | The drill in [operations.md](operations.md) |
| NFR6 | Mobile usability | Met in an emulated viewport | Both widths measured in Chrome. Not checked on a physical phone. |
| NFR7 | Accessibility | Met for the checks listed | Keyboard run, contrast and label measurements. No screen reader was used. |
| NFR8 | Browser compatibility | Partly met | Chrome, Edge and Firefox on Windows. Android Chrome and iOS Safari still need real phones. |
| NFR9 | Reproducible installation | Met | Timed install from a fresh clone |
| NFR10 | Maintainability and regression checks | Met | One command, this list, and 32 deliberately broken rules that the tests caught |
