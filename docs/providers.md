# Calendar providers

Both providers reduce events to the same neutral shape (`CalendarEvent`):
start, end, all-day, marked free, has other attendees, I declined, is focus.
Nothing else (titles, attendees, descriptions) is kept.

## Reclaim.ai

Reclaim's REST API is not officially documented. This project relies on the
following, verified on 2026-12-23 with a personal API key.

- Base URL: `https://api.app.reclaim.ai`
- Auth: `Authorization: Bearer <RECLAIM_API_KEY>`
- Request: `GET /api/events?start=YYYY-MM-DD&end=YYYY-MM-DD&calendarIds=<id>&calendarIds=<id>...`
  - Without `calendarIds` only the primary calendar is returned.
  - The primary calendar is always included, so results are filtered by
    `calendarId` on our side.
- Response: a JSON list of events. Fields used:

| Reclaim field | Meaning | CalendarEvent |
|---|---|---|
| `calendarId` (int) | Reclaim calendar ID | filter only |
| `eventStart`, `eventEnd` | ISO 8601 with offset, e.g. `2026-12-07T09:00:00.000-08:00` | `start`, `end` |
| `allDay` (bool) | all-day event | `all_day` |
| `free` (bool) | shown as free | `marked_free` |
| `attendees[]` (`self`, `resource`, `responseStatus`) | `responseStatus` is `ACCEPTED`, `DECLINED`, `TENTATIVE` or `NEEDS_ACTION` | `has_other_attendees` (any non-self, non-resource attendee), `self_declined` (self attendee `DECLINED`) |
| `category` | e.g. `FOCUS`, `EXTERNAL`, `ONE_ON_ONE`, `RECLAIM` | `is_focus` when `FOCUS` |

`/api/events/v2` also exists with a different shape (`eventDate`,
`attendeesAndResources`, `freeBusy`, `reclaimData.eventCategory`); it is not
used.

### Finding your calendar IDs

The primary calendar's ID:

```bash
curl -s -H "Authorization: Bearer $RECLAIM_API_KEY" \
  https://api.app.reclaim.ai/api/calendars/primary | jq '.id, .name'
```

IDs of every connected calendar that has events this week:

```bash
curl -s -H "Authorization: Bearer $RECLAIM_API_KEY" \
  "https://api.app.reclaim.ai/api/events?allConnected=true&start=$(date +%F)&end=$(date -d '+7 days' +%F)" \
  | jq '[.[].calendarId] | unique'
```

## Google Calendar

Official API v3, `events.list` with `singleEvents=true` per configured
calendar, field mask
`items(start,end,transparency,eventType,status,summary,attendees(self,responseStatus,resource)),nextPageToken`.

| Google field | CalendarEvent |
|---|---|
| `start.dateTime` / `start.date` | `start`, `all_day` when `date` |
| `transparency == "transparent"` | `marked_free` |
| attendees not `self` and not `resource` | `has_other_attendees` |
| `self` attendee `responseStatus == "declined"` | `self_declined` |
| `eventType == "focusTime"` or `summary` matches `GOOGLE_FOCUS_TITLE_PATTERN` | `is_focus` |
| `status == "cancelled"` | skipped |
