# Crew board

Skippers post openings for their boat; sailors offer to crew. Nothing here can change results, ratings, fees or
payments.

## Who can do what

| Login | Created by | Can do |
|---|---|---|
| **Nobody (no login)** | n/a | See the public board (`/crew`); sign up to crew. The answer comes by email; to follow or withdraw a request they sign in with the same email address. |
| **Crew account** (optional) | The sailor, at `/crew/join` | Everything above, plus see and withdraw their own sign-ups from any device. |
| **Skipper** | The race committee | For their linked boat(s) only: post/close openings (for any race or one specific race), edit crew notes and contact details, accept or decline requests. |
| **Race committee** | A site administrator | Everything as before, plus *Crew board* in the menu: approve skipper requests, create/link skipper logins, delete spam. A committee member who also sails can be linked to their own boat(s) and then manages that boat's crew exactly like a skipper (see below). |

Each login has a role (`rc`, `skipper`, `crew`) and, separately, a list of linked boats. Only `rc` reaches
`/api/manage/*`; skipper and crew accounts are refused there with 403. A `skipper` or `rc` account can read or change
crew rows only for the boats linked to it; a `crew` account can never be linked to a boat.
Accounts made in the Django admin are `rc`; accounts made through the site are never `rc`.

## Setting up a skipper

1. The skipper opens **Sign in, then "Request a login"** (`/crew/join`) and picks their boat.
2. In **Crew board, Login requests** the committee clicks *Approve*, chooses a username and a temporary password
   (15+ characters) and confirms the boat(s). Or create a login directly under *Skipper logins*.
3. Give the skipper the temporary password. At first sign-in they must choose their own.
4. To reset a skipper's password or disable the login, use the site admin like any other account. Linking a
   second boat, or unlinking one, is under *Skipper logins*.

## Members who skipper (Cognito sign-in with a club website)
**Who can do what:** anyone can use the crew board and offer to crew. Managing a boat's crew is for club members.
Before you link a boat by hand, make sure the person is a member.

**No waiting when the email matches:** if the member's sign-in email is the *contact email* you hold on that boat (Boats
page) and the boat name matches, they are linked as the boat's skipper immediately, since they proved they own that
mailbox when they signed in. Keep boat contact emails up to date and most skippers never need approving. A rejected
claim is never overridden this way.

When the club website can tell this app which boat a member lists (`MEMBER_PROFILE_URL`, see
`docs/AUTHENTICATION.md`), a member whose boat name matches one of your boats appears under *Crew board, Boat claims*.
**Approve** only if they really skipper or co-own the boat: approving links them, so they see that boat's crew
sign-ups, including sailors' contact details. **Reject** if it is not theirs. The member sees "Waiting for the race
committee" until you decide. You can still link or unlink boats by hand under *Boat links*.

## Regular crew for the season
**Joining.** A sailor picks a boat on the crew board and picks *Every race this season* (or presses "Ask to crew all season"). When the skipper accepts, they are **regular crew**: they count as sailing every race the boat does, until
they say otherwise. A sailor accepted for one race or event is on that one only and is never asked.

**The roster.** On a boat's tab in *My boat's crew*, **Crew roster** lists the regular crew and, for each upcoming race
or outside event (next 15), who is *in*, *out* or *asked, no answer yet*, plus any openings and how many are filled.
The skipper can mark someone in or out by hand. Marking out a sailor accepted for that one race frees their place as well;
they stay on the list and can be marked in again, and *My sign-ups* tells them.

**The week-before email.** A scheduled job (the `scheduler` service, hourly) emails each regular crew member:
| Days before the race | What happens |
|---|---|
| 7 | "Can you sail this one?" with a link to answer Yes or No |
| 4 | one reminder if still unanswered |
| 3 | still unanswered: marked *out*, a spot is **opened to everyone**, the skipper is told |
A **No** at any time does the same straight away. A later **Yes** takes the opened spot back if nobody has filled it.
If it has been filled, the sailor stays *out* and is told so, the skipper gets one email, and the roster shows "out, would
like to sail". Only the skipper can take them as one more: **Mark in** asks first, as Accept does. Marking in anyone who
was out asks the same when the boat is full.
Someone on the regular crew twice (for the season and for a series) is asked once, and one answer covers both, also if
they join the second way after answering. What the sailor or the skipper said always counts before a missed deadline.
If the skipper has closed or deleted that race's opening, no spot is opened; they are still told.
An answer counts only for the boat that asked. If the sailor has left it since, the old email and an old page change
nothing and say so, even if they now sail the same race on another boat. Links sent before boats were part of the
signature work only for a sailor who has never left a boat with that request.
The opened spot is an ordinary opening on the crew board, so opted-in sailors who are not already signed up for that
race get the usual alert email. The links need no login (they are signed per sailor, race and boat), and answering takes a
click, so an email scanner cannot answer for anyone. A boat added inside the 3-day deadline is not asked. Nothing is
sent unless `CREW_MAIL_FROM` is set. The timings are the constants at the top of `backend/crew/season.py`.

## Email: a digest, or follow a boat
Crew alerts are a **digest** by default: one email a day or a week (the sailor picks) listing every boat that needs
crew, sent at about 7am by the hourly job, and **only when something in it is new** since their last one. Races the
sailor has already signed up for, and full or closed openings, are left out. A sailor can also **follow boats**: those
boats' openings are emailed straight away (one email per posting, or one per batch for a series) and are left out of the
digest. Every email links to a settings page (change frequency, pick boats) and to unsubscribe. Asking to subscribe an
address that is already confirmed changes nothing; it mails a settings link to that address instead.

## Crew size and open spots
On a boat's tab, under *About and contact*, set **How many do you take racing, you included** (say 7). From then on
open spots work themselves out for every race: **that number, minus you, minus the regular crew who are in** (or still
being asked). A regular who says no, or does not answer by the deadline, frees a spot. Marking someone out or in on the
roster does the same. Recruiting a new regular takes a spot away. Whatever is left is posted on the crew board as one
automatic opening per race, for every race coming up this season, and opted-in sailors are emailed (reopening a full race
emails them again). On a windy day, change **Takes N aboard** on that race's card on the roster: only that race changes.

**What the skipper changes, stays.** An automatic opening they close or delete is not posted again for that race until
they reopen it or post one. Their own notes are kept. If they change its number of spots, that number stays and stops
following the roster, until they set *Takes N aboard* for that race. Openings posted by hand count within the crew size:
with a crew of 4, a hand-posted "Bow, 1 spot" leaves 2 in the automatic one, which closes when nothing is left over.

With no crew size set, openings are only the ones the skipper posts by hand; a new season recruit then fills the oldest
opening posted before they joined, for any race or for each race it names.

## Spots, full openings and deleted openings
- **One person, one spot.** A sailor has one request per boat and race, and someone on the regular crew who was also
  accepted for a race counts once. People are matched by email address.
- **Full.** A sailor cannot ask for an opening that has just filled. A skipper who accepts one more than there is room
  for is told so first, and can take them anyway. For regular crew every race and event they would sail is checked, and the
  full ones are named. With no crew size set, a race counts as full when its openings are.
- **Deleting an opening** keeps the crew accepted through it on the roster. Sailors still waiting are emailed that it is
  gone, and their request is closed. Closing an opening changes nobody.
- **Ending recruitment is not pulling out.** Closing or deleting an opening, moving it to another race, or losing one
  sailor leaves the race ticked and on the roster while crew are counting on it. Closing keeps it even with nobody aboard
  yet. Only un-ticking it cancels it. An opening posted by mistake and deleted before anyone joined leaves nothing behind.
- **Changing its race** is refused once crew are accepted on it. Requests still waiting stay with the race they were for.
- **Out-of-date pages.** If an opening changed after a skipper opened it, their edit or delete is refused and they see how it
  is now; wording typed in an edit is kept. If it changed after a sailor opened the sign-up form (race, date or position),
  nothing is sent: the form shows what the opening is now and asks again. If it has closed or filled, the same form lets
  them choose another boat or race, and sends nothing until they do. The whole season is only ever asked for by picking it,
  and the form says beside the button what is being asked for. What they typed stays until it is sent or they leave the page. A sailor's own old page
  cannot withdraw them from a boat they have joined since, and a skipper's cannot decline them there. A page loaded before
  such checks existed cannot say what it showed, so for a sign-up that has changed boats it has to be reloaded first.
- **Leaving a boat.** That boat can no longer see or accept the sailor's offer to crew elsewhere, however many boats its
  skipper manages. To come back, the sailor asks the boat again. Leaving ends every regular place on that boat, for the
  season and for any series, and closes any request for one that the boat had not accepted. A race they were accepted for by itself stays, and the email to the skipper names it.
- **Two places, one person.** Regular crew who withdraw a request for one race are out of that race too, and stay on the
  crew for the others. Being accepted for a race by itself counts before what they said as regular crew, on every screen
  and in every email. The reminder page and their race list say so, and a No there gives up both.
- **Past or cancelled races** leave the skipper's list and can no longer be answered. The same goes for a request for a whole
  series once it has no race left to sail; a new date brings it back. A series with no dates yet can still take crew.
- **An inactive boat** has no openings on the board and sends no alerts.

## Races and series
Under **Which races we are sailing** a skipper ticks a whole series at once or individual races. The race committee's
series entry is the default. A race or event the boat has an open opening or accepted crew for is ticked as well, until the
skipper says otherwise: what the skipper last said always wins. **Un-ticking a race cancels it for the boat**: the crew who were counting on it get one
email each, however many ways they are on the crew, listing the races (with an optional note), the boat's openings for those races close, and nothing more is asked of
the crew for them. Accepted places and waiting requests are kept, and both the sailor and the skipper see "not sailing"
beside them. Nobody new can ask for or be accepted onto that race on that boat; other boats are not affected. Sailors still
waiting get no email, and can be answered if the boat comes back. Ticking it again emails "racing after all". Races the committee has not entered the boat in can be
ticked too. When posting an opening, choose **Every race in <series>** to make one opening per race the boat is sailing;
subscribers get a single email listing the races, not one per race. Un-entering an outside event does the same.
Reopening or posting an opening for something the boat had left also means it is sailing it after all, and the crew are
emailed.

**When an email does not go.** If some crew could not be emailed about a race being off or back on, the skipper is told
how many, and the boat's tab offers *Try again*, which reaches only those sailors. It goes away once they are told, or when
the message is no longer true (the boat changed its mind, the sailor left, the race is over). While email is turned off,
*Try again* says so and the list stays. A cancellation made while email is off is not put on the list.

## Other clubs' events
The club website publishes the channel race calendar at `/schedule.json`. The race app reads it (nightly, and from the
*Update other clubs' events* button in *Crew board*), skipping events the club hosts itself, which are scored races
here. A skipper ticks the events the boat is entering under *Other clubs' events* on their boat's tab. Those events then
appear on the roster, can have openings, can be signed up for, and trigger alerts exactly like our own races. An event
that disappears from the schedule is switched off, not deleted. Needs `CLUB_WEBSITE` set to the https address.

## Race committee who sail
Under *Crew board, Skipper logins* the committee lists skipper accounts and committee accounts together. Link a boat
to a committee account and that person gets **My boat's crew** in the menu (and the red request count), limited to
their own boats. Their committee access is unchanged, and they can still see every sign-up under *Sign-ups* as before.

## Privacy

A sailor's name, email, phone and message are visible to **the skipper of the boat they asked about and the race
committee only**. The public board shows counts ("2 interested") and the skipper's own posting text. A sailor who
offers to crew on *any boat* for a race is visible to skippers who have an open posting for that race; the same goes for an
outside event, or for a series the sailor has left a boat in. An offer for *any race* is visible to skippers with any
open posting for a race still to come. After a
skipper accepts, the sailor sees the skipper's contact details, but only the route the skipper chose (through the
site, email or phone).

## Notifications

In the app: a skipper sees a red count in the header and on the *Requests* tab until they respond or press
*Mark all as seen*.

By email (when `CREW_MAIL_FROM` is set): the skipper is told when someone asks to crew on their boat and when an accepted
sailor withdraws; the sailor is told when a skipper accepts or declines. The request email names no sailor: the details
are behind the skipper's sign-in.

A boat with no skipper login has its contact email told at most once a week. Only an email that the mail service accepted
counts: after a failure the next request tries again, and meanwhile the page says the skipper could not be emailed.
Accepted for sending is not proof that it arrived.

An offer for *any boat* is emailed to the skippers who have a place left in an opening that fits it. When no skipper can
be emailed (no opening fits, or the boat has no login and no contact email), the sailor is told so on the page, and the
address in `CREW_COMMITTEE_EMAIL` is told if it is set. The hourly job then emails the sailor **once**, when an opening
that fits has a place, and tells that boat's skipper someone is waiting. None of these emails name the sailor.

### Crew alerts by email
Sailors can ask, on the crew board, to be emailed when a boat posts that it needs crew for a **specific race**
(postings for "any race" send nothing). Rules:

- The address is asked to **confirm** through a link first; until then nothing is sent.
- A sailor already signed up for that race (on any boat, not withdrawn or declined) is **not** emailed.
- Each sailor gets at most **one** email per posting. Changing the wording of a posting does not resend it; changing
  its race or reopening it does.
- The email names the boat, race, position and the skipper's note, with a link to the crew board and a link that
  stops the alerts. It never contains anyone's phone or email.
- At most 300 sailors are emailed per posting.

Switch it on by setting `CREW_MAIL_FROM` (see `.env.example`). It sends through Amazon SES with the server's own AWS
role, so the role needs `ses:SendEmail` on the sender identity, and SES must be out of the sandbox before strangers
can receive mail. With `CREW_MAIL_FROM` empty the sign-up form is hidden and nothing is sent. `CREW_COMMITTEE_EMAIL` is optional. `PUBLIC_URL` must be the
address people use (including a `/results` prefix if the app lives under one) because the email links use it.

## Abuse protection

- Every anonymous write (sign-up, skipper request, crew registration) needs the site's CSRF token, includes a
  hidden "honeypot" field that real people never fill, and is limited per address per hour (sign-ups 6, skipper
  requests 3, registrations 3). Someone signed in gets 6 sign-ups an hour on their own account, with at most 30 an
  hour from one address across all accounts. Only a salted hash of the address is stored, and it is deleted after two days.
- One sailor can't sign up for the same target twice, and a boat holds at most 40 waiting requests.
- The same opening posted twice within 30 seconds (a double tap or a retry) is saved once.
- Field lengths are capped, emails validated, and passwords follow the same policy as every other account.
- Spam that gets through: delete it under *Crew board, Sign-ups*.
- Not covered: a determined person using many addresses. If the board is attacked, put a CAPTCHA or CDN rate limit
  in front, or set the sign-ups to require an account.

## Responsibility wording (draft, needs review)

The crew board shows a short notice, requires a sailor to tick an acknowledgement before sending any request (the time
is saved on the request), and reminds skippers they are responsible for their boat and crew. The wording is **draft text
that has not been reviewed by a lawyer or insurer**. It all lives in `frontend/src/lib/crewTerms.ts`: edit it there.
