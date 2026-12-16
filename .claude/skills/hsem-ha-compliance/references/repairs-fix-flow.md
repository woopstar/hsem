# Fixable repair issue recipe

Use when HSEM can fix a user-visible problem with one confirmed action. The working
example is the disabled input entities repair of issue #1513:
`utils/disabled_entities.py`, `repairs.py` and `EntityAvailabilityTracker`.

## Pieces

1. **Util module** (`utils/<thing>.py`) with
   `sync_<thing>_issue(hass, entry_id, inputs, raised) -> state`:
   - Compute the current state. If it equals `raised` (not `None`), return early.
   - Otherwise call `ir.async_create_issue(hass, DOMAIN, f"{KEY}_{entry_id}",
is_fixable=True, severity=ir.IssueSeverity.WARNING, translation_key=KEY,
translation_placeholders={...}, data={...})`, or `ir.async_delete_issue(...)`.
   - `raised` is `None` on a coordinator's first cycle, so an issue left by the
     coordinator before a reload is reconciled.
   - `data` values must be `str | int | float | None`: join a list with a separator.
2. **Call it every cycle** from a tracker that always runs and knows the entry id
   (`EntityAvailabilityTracker(entry_id)`).
3. **`repairs.py`**:

   ```python
   from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow
   from homeassistant.components.repairs.models import RepairsFlowResult


   class FixFlow(ConfirmRepairFlow):
       def __init__(self, ids: list[str]) -> None:
           super().__init__()
           self._ids = ids

       async def async_step_confirm(self, user_input=None) -> RepairsFlowResult:
           if user_input is not None:
               do_fix(self.hass, self._ids)
           return await super().async_step_confirm(user_input)


   async def async_create_fix_flow(hass, issue_id, data) -> RepairsFlow:
       ...  # match the issue_id prefix, else raise ValueError
   ```

   Import `RepairsFlowResult` from `repairs.models`: pyright rejects the private import
   from `repairs.issue_handler`. Enable an entity with
   `er.async_get(hass).async_update_entity(entity_id, disabled_by=None)`. Home Assistant
   reloads the owning config entry about 30 s later.

4. **Translations**: `issues.<key>.title` and
   `issues.<key>.fix_flow.step.confirm.{title,description}`, in all four languages.
   A list goes in a placeholder as a markdown bullet list (`{entities}`), with `{count}`.

## Tests

- Patch the util module's `er.async_get` with a small fake registry (`entities` dict,
  `async_get`, `async_update_entity`) whose entries carry real
  `er.RegistryEntryDisabler` values.
- Patch the util module's `ir` and assert the create, update, delete and no-op
  transitions.
- Fix flow: set `flow.hass`, stub `flow.async_create_entry`, call
  `async_step_confirm({})`. For the form path, patch
  `ConfirmRepairFlow.async_step_confirm`: the real one needs Home Assistant's frame
  helper.
