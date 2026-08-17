"""Release history rendered by ``/changelog``.

This is developer-authored content, not user input: the template renders
``text`` and ``notes`` with ``|safe`` so entries may contain inline markup
(links, ``<code>``). Never populate this module from a request.

Schema -- each release is a dict:

    version       "26.8"          Display version. Scheme is YY.M.
    title         "August 2026"   Human label shown beside the version slab.
    date_display  "August 2026"   Publication line under the heading.
    year          2026            Used to build the year jump-nav.
    headline      str             Optional theme for the month; "" to omit.
    groups        [Group]         One or more item groups.

A Group is ``{"label": str | None, "items": [Item]}``. ``label`` carries the
legacy point-release numbering (24.4.1, 24.4.2); pass ``None`` for releases
that are a single flat list.

An Item is ``{"category": str, "text": str, "notes": [str]}`` where category is
one of CATEGORIES and ``notes`` are optional sub-bullets.
"""

# Ordered by display priority; also drives the filter chips and their colors.
CATEGORIES = ("Added", "Improved", "Fixed", "Changed")

RELEASES = [
    {
        "version": "26.8",
        "title": "August 2026",
        "date_display": "August 2026",
        "year": 2026,
        "headline": "Team accounts and security hardening",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Welcomed the <a href=\"https://www.soa.org/\" target=\"_blank\" rel=\"noopener\">Society of Actuaries</a> as a Bronze sponsor of Summer Contest 2026.",
                        "notes": [
                            "Sponsors and partners now also appear on the Summer Contest page, and each logo is sized by sponsorship tier.",
                        ],
                    },
                    {
                        "category": "Added",
                        "text": "Added a self-service team dashboard where team accounts can manage members and settings.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added an audited team administration panel for admins, including linking legacy team accounts to the new system.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Imported the MIT Integration Bee and N&aacute;boj contest problem sets.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a live LaTeX preview of your answer while submitting a solution.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Disabled legacy login identities and required reauthentication for affected accounts as part of a security upgrade.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Normalized problem statement source formatting across the site for more consistent rendering.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Closed several security issues, including a fix ensuring contest submissions stay hidden until each contest's embargo window ends.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed value-based grading so numeric answers from the newly imported contests score correctly.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "26.7",
        "title": "July 2026",
        "date_display": "July 2026",
        "year": 2026,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added a clock tool page for timing practice sessions.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Removed the Leading Aces Academy sponsor card from the homepage.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a homepage scrolling issue and a dark mode color bug.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a bug in the info dropdown menu in the site header.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed submission limit and lock logic affecting multiple-choice problems, Zen mode, and the API.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "26.6",
        "title": "June 2026",
        "date_display": "June 2026",
        "year": 2026,
        "headline": "Sitewide redesign, problem engagement, and performance work",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added upvotes, community difficulty voting, private notes, and issue reporting on problem pages, plus a personal &ldquo;My Notes&rdquo; study index.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added course enrollment with progress tracking, course-list progress indicators, and a My Courses navigation link.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a per-category solved/points breakdown, solved-problems list, and recent activity feed to user profiles.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added optional live auto-refresh and a freeze option for contest scoreboards, plus a persistent submissions-left counter on contest problem pages.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added an overall standing banner to the rankings page and made point, rating, and streak leaderboards handle ties correctly.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Rolled out a sitewide visual redesign with a new design system, followed by a bold poster pass with ink-edged cards and maroon banners.",
                        "notes": [
                            "Applied across the homepage, problems, contests, courses, profile, auth, math gym, rankings, admin, and submissions pages.",
                        ],
                    },
                    {
                        "category": "Improved",
                        "text": "Sped up page loads by fixing slow database queries and adding indexes on contest, ranking, and problem-listing pages.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed Zen mode, which was completely broken due to a missing session token, including its repeat-problem prevention.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a broken team page, missing contest verdict alerts, and bad-gateway errors during site startup.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a bug that exposed other organizations' problem lists, a hole that let non-participants submit fake PvP records, and a non-working See More button on clipped cards.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "26.5",
        "title": "May 2026",
        "date_display": "May 2026",
        "year": 2026,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Multiple-choice problems now lock after two wrong submissions to prevent guess-spamming.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a rolling rate-limit lock on repeated wrong submissions for non-multiple-choice problems.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Renamed remaining &ldquo;Tops Online Judge&rdquo; text across the site to TopsOJ.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed the lock timing and improved the message shown when a problem is temporarily locked.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed UI markup and input handling bugs in the Be Perfect game.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed dark mode contrast and spacing issues on the homepage and dashboard stats.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "26.4",
        "title": "April 2026",
        "date_display": "April 2026",
        "year": 2026,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Improved",
                        "text": "Rankings now let you jump straight to your own position on the leaderboard, with ties broken consistently.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "26.3",
        "title": "March 2026",
        "date_display": "March 2026",
        "year": 2026,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added a filter to browse problems by point value.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a bug that could break score submission in the Mental Math game.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "26.2",
        "title": "February 2026",
        "date_display": "February 2026",
        "year": 2026,
        "headline": "Zen Mode, Courses, and a redesigned homepage",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added Zen Mode, a distraction-free practice mode with instant problem selection, an onboarding walkthrough, and configurable settings.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a Courses section with lessons, enrollment, and progress tracking.",
                        "notes": [
                            "Launched with intro algebra, geometry, and counting &amp; probability curricula.",
                        ],
                    },
                    {
                        "category": "Added",
                        "text": "Added dynamic team member profiles with an admin editor for the Our Team page.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added quick filter buttons, active filter chips, and pagination/sort summaries to the problems list.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added an upcoming contests card, stats card, and announcement tag filtering to the homepage.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a public ranking API endpoint.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Redesigned the homepage hero banner, leaderboard sidebar, and announcement cards.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Redesigned the settings page.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Reorganized the navbar and rankings/organizations tabs, and improved dark mode toggle behavior sitewide.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed bugs in the problems and rankings API, including tag parsing and the streak leaderboard query.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "26.1",
        "title": "January 2026",
        "date_display": "January 2026",
        "year": 2026,
        "headline": "Contests, tournaments, and the 2024 annual report",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added a smart suggestions modal to the problems page to help you find what to try next.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Published the 2024 annual report, with a new solved-by-month chart.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a grace period and a new leaderboard for problem-solving streaks.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added bonus round scoring to the tournament results table.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed several annual report bugs, including an incorrect percentile baseline, and stopped the report overlay from reappearing after it had been viewed.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed streak tracking so it updates correctly and refreshes the profile banner.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed incorrect tournament team and guts score totals.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed the tournament page so it lists all linked teams, and added support for linking teams by username.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed guts contest navigation and prevented contest submissions from being duplicated on page refresh.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed the homepage so logged-out users see the landing page, and fixed user-specific filters redirecting properly to login.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "25.12",
        "title": "December 2025",
        "date_display": "December 2025",
        "year": 2025,
        "headline": "Imposter party game and year-end Wrapped recap",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Launched a new Imposter party game with classic and stealth modes.",
                        "notes": [
                            "Added custom word list uploads and preset word packs.",
                            "Added a mystery word reveal mode and default player names.",
                            "Added an end screen after the final reveal.",
                        ],
                    },
                    {
                        "category": "Added",
                        "text": "Introduced an annual Wrapped year-in-review report with a personalized recap and a prompt modal accessible from the navbar.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Polished the Imposter game's UI, feedback, and mobile layout, and hid round info and word choices until the proper reveal moment.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Refined the Wrapped recap's typography, animations, and glass-effect styling.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a bug in the annual report calculations.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "25.11",
        "title": "November 2025",
        "date_display": "November 2025",
        "year": 2025,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Fixed",
                        "text": "Regraded the 2025 AMC contests to correct scoring errors.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "25.10",
        "title": "October 2025",
        "date_display": "October 2025",
        "year": 2025,
        "headline": "Homepage redesign and contest browsing improvements",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added search filters and tag-aware pagination to the contests page.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a Discord-only Problem of the Day placeholder to the Math Gym page.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Redesigned the Math Gym landing page.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Reworked the homepage hero section with a redesigned layout, fixed background layering, and tighter spacing.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Improved the mock contest generator's pre-generation screen.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed Full Solution contest problems appearing out of numeric order.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed the homepage logo centering and feature card grid layout.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "25.8",
        "title": "August 2025",
        "date_display": "August 2025",
        "year": 2025,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added a contest answer-preview page that shows the rendered problem statement next to an editable answer box before you submit.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Redesigned the homepage with a sticky navbar, login and sign-up buttons in the hero section, and a refined Learn More section.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "The weekly leaderboard now also shows your own rank even when you're outside the top 3, over a wider 20-day window.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed the tournament editing page, whose problem and team list controls were broken by leftover merge-conflict markers.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "25.7",
        "title": "July 2025",
        "date_display": "July 2025",
        "year": 2025,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added a personalized &ldquo;Problems you might find challenging&rdquo; recommendation panel to the problems page, based on your submission history.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed an API bug that exposed a user's password hash in login-confirmation responses.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "25.6",
        "title": "June 2025",
        "date_display": "June 2025",
        "year": 2025,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Showed how many submissions on the problems page come from mobile platforms.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a Show All API Keys page in account settings, listing every key's platform and creation date and letting you delete individual keys.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Switched TopsOJ Mobile and other API clients to log in with a username and password instead of a manually copied API key.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "25.5",
        "title": "May 2025",
        "date_display": "May 2025",
        "year": 2025,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added support for submitting problem answers from the TopsOJ Mobile app.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added rate limiting on login attempts and made API keys expire after 14 days.",
                        "notes": [
                            "Regenerating a key now automatically invalidates the old one.",
                            "Added a clearer safety warning in account settings.",
                        ],
                    },
                ],
            }
        ],
    },
    {
        "version": "25.4",
        "title": "April 2025",
        "date_display": "April 2025",
        "year": 2025,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added an animated gradient bubble effect to the homepage.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added contest admin controls.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added API key login and authentication support.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Redesigned the profile page with new customization options, including a show/hide toggle for information.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Improved dark mode styling on the profile page.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed contest permission handling.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "25.3",
        "title": "March 2025",
        "date_display": "March 2025",
        "year": 2025,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added a submission activity heatmap to user profiles.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a weekly leaderboard.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added file upload support for contest submissions, with size limits and a submission checkbox.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a grading page for reviewing and scoring file-based contest submissions.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added next/previous navigation, with hotkeys, between contest problems.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Reworked the math gym cards and improved dark mode styling.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Updated the scoreboard to account for Euclid contest submission timing.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed several Euclid contest timer bugs.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a grading bug and a submitted-file bug.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed an issue causing excessive redirects.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "25.2",
        "title": "February 2025",
        "date_display": "February 2025",
        "year": 2025,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added a new Euclid contest type with its own scoring and file-preview support.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added the ability to bookmark problems.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Restyled the bookmark icon to match the TopsOJ theme.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Updated the team page.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed problem list sorting and navigation issues.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a bug when creating tournaments.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed the problem-solved sorting error.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed filter storage and previous-filter toggle bugs.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a submission limit bug for standard-style contests.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "25.1",
        "title": "January 2025",
        "date_display": "January 2025",
        "year": 2025,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Improved",
                        "text": "Updated the add-problem-to-list page.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a bug where problem list filters were not being saved correctly.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a ticket-reported bug affecting the site.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "24.12",
        "title": "December 2024",
        "date_display": "December 2024",
        "year": 2024,
        "headline": "Tournament expansion",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Expanded tournaments with team management, scoring multipliers, and tournament problem lists.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added natural sort ordering to the problems page.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Redesigned the team page styling.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a tournament status display bug.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed the server uptime display.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed various tournament bugs and tightened permissions.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "24.11",
        "title": "November 2024",
        "date_display": "November 2024",
        "year": 2024,
        "headline": "Tournaments and problem list leaderboards",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added a leaderboard for problem lists.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added tournament creation for admins, including naming tournaments and adding teams.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "24.10",
        "title": "October 2024",
        "date_display": "October 2024",
        "year": 2024,
        "headline": "Problem lists and organization tools",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added problem lists so organizations can create and manage curated sets of problems.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a quick problem-creation link to the organization dashboard.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Organization admins can now create contests and add problems to private contests.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Organization admins can no longer delete their own organization.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Closed a security gap that allowed XSS attacks on the contest page.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed several contest display bugs.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "24.9",
        "title": "September 2024",
        "date_display": "September 2024",
        "year": 2024,
        "headline": "Contests, mental math, and organizations",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added a confirmation page before joining a contest, along with new contest join restrictions to prevent accidental entries.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added an optional window timer display on contest listings.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added an organization admin role with its own dashboard permissions.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added your current ranking position to the home page.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Adjusted mental math penalty scoring and updated its description.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Updated the mock contest generator's problem type and scoring.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed mental math ranking bugs.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed problem todo pagination, problem search, and a contests page rendering timing bug.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed several bugs in viewing and joining private organization contests.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a weekly leaderboard bug and updated the rankings page.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "24.8",
        "title": "August 2024",
        "date_display": "August 2024",
        "year": 2024,
        "headline": "Ratings, search, and problem discovery",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Launched user and problem ratings, with per-problem rankings, solve-time tracking, and contest-weighted rating calculations.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added rating graphs and highlights to user profiles.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a mental math ranking page and time tracking.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added AMC-style formatting and updated AMC problem displays.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added full-text search for problems.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a random-problem button and a filter to hide already-solved problems.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a problem to-do list page.",
                        "notes": [],
                    },
                    {"category": "Added", "text": "Added a course view.", "notes": []},
                    {
                        "category": "Fixed",
                        "text": "Fixed security vulnerabilities allowing XSS and CSS injection.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a bug on the problem-of-the-day ranking page.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "24.7",
        "title": "July 2024",
        "date_display": "July 2024",
        "year": 2024,
        "headline": "Daily streaks and private contests",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added daily streaks and bonus points, with follow-up fixes to streak tracking and display.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added private contests with per-organization visibility controls.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a new Perfect Square game to the Math Gym, with the ability to save game settings.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added guts round export and an animated logo for contests.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added contests and a popular-problems display to the organization home page.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Users can now view their own past submissions.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Improved the home screen layout.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Improved dark-mode display by inverting problem images.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a bug in answer key generation and in the AMC 8 mock display.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed two security bugs.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "24.6",
        "title": "June 2024",
        "date_display": "June 2024",
        "year": 2024,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added a resources page and updates to the Math Gym triangulate game.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a timer and timed-mode setting for practice sessions.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a leaderboard to the organization home screen.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added more contests to the mock generator.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Redesigned the home page layout.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Restricted organization data management to admins and superadmins.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed pagination bugs, including one that broke on Safari and WebKit.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a bug in joining and leaving organizations; organization owners can no longer leave their own organization.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed mock generation for past AIME contests that don't have separate I/II versions.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a display bug affecting mobile devices.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "24.5",
        "title": "May 2024",
        "date_display": "May 2024",
        "year": 2024,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Added a navbar link for quick access to your organization.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a bug where LaTeX would fail to render in problem statements.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed bugs in the organization scoreboard and dashboard pages.",
                        "notes": [],
                    },
                ],
            }
        ],
    },
    {
        "version": "24.4",
        "title": "TopsOJ April Version",
        "date_display": "April 6, 2024",
        "year": 2024,
        "headline": "Organizations launch",
        "groups": [
            {
                "label": "24.4.1",
                "items": [
                    {
                        "category": "Added",
                        "text": "Added search by points (upper and lower bound supported).",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added ranking for most points in the last 7 days.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Made several limited features public, for users who aren't logged in.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Patched and balanced some triangulate features.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Improved attributions and added recent AMC 8/10/12 problems.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed positioning errors.",
                        "notes": [],
                    },
                ],
            },
            {
                "label": "24.4.2",
                "items": [
                    {
                        "category": "Added",
                        "text": "Added the option for users to hide problem tags.",
                        "notes": [
                            "The option to view this can be toggled in user settings.",
                            "Problem lists will now display whether tags are hidden or not.",
                            "This setting is overridden in the problem itself, where a temporary button can show or hide tags at will (default hidden).",
                        ],
                    },
                    {
                        "category": "Added",
                        "text": "Added a filter so you can hide problems you have solved.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "You can now sort problems by category, name, solves, or point value by clicking the corresponding title in the problems table.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed dark mode in changelog.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed security bugs involving user submissions.",
                        "notes": [],
                    },
                ],
            },
        ],
    },
    {
        "version": "24.3",
        "title": "TopsOJ March Version",
        "date_display": "March 3, 2024",
        "year": 2024,
        "headline": "",
        "groups": [
            {
                "label": "24.3.1",
                "items": [
                    {"category": "Added", "text": "Added triangulate.", "notes": []},
                    {
                        "category": "Improved",
                        "text": "Balanced and fixed triangulate.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed bugs involving post contest.",
                        "notes": [],
                    },
                    {"category": "Fixed", "text": "Contest display fixes.", "notes": []},
                ],
            },
        ],
    },
    {
        "version": "24.2",
        "title": "TopsOJ February Version",
        "date_display": "February 3, 2024",
        "year": 2024,
        "headline": "",
        "groups": [
            {
                "label": "24.2.1",
                "items": [
                    {
                        "category": "Added",
                        "text": "Began tag adding to problems.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added contest join confirmations.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Enlarged all problems.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Highlights user in rankings.",
                        "notes": [],
                    },
                ],
            },
        ],
    },
    {
        "version": "24.1",
        "title": "TopsOJ January Version",
        "date_display": "January 1, 2024",
        "year": 2024,
        "headline": "Dark mode beta and the Mock Generator",
        "groups": [
            {
                "label": "24.1.1",
                "items": [
                    {
                        "category": "Added",
                        "text": "Added next set/problem for live contests.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Changed the &ldquo;efficiency&rdquo; stat to &ldquo;general rating&rdquo;.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Changed ranking icons and gradient.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Massive contest query optimizations.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed admin backend bugs and displays.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed a variety of team contest bugs.",
                        "notes": [],
                    },
                ],
            },
            {
                "label": "24.1.2",
                "items": [
                    {
                        "category": "Added",
                        "text": "Officially released dark mode as beta.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added time zone aware URLs in contest start and end times.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Finished Our Team, Uptime, and Changelog in the info section.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed email sending bugs.",
                        "notes": [],
                    },
                ],
            },
            {
                "label": "24.1.3",
                "items": [
                    {
                        "category": "Added",
                        "text": "Implemented and released the Mock Generator.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Implemented and added contest timed windows.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a Discord section in Info using a Discord widget.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Improved rating algorithm (releasing next month).",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Repaired some more broken problems.",
                        "notes": [],
                    },
                ],
            },
        ],
    },
    {
        "version": "23.12",
        "title": "TopsOJ December Version",
        "date_display": "December 1, 2023",
        "year": 2023,
        "headline": "Math Gym begins",
        "groups": [
            {
                "label": "23.12.1",
                "items": [
                    {
                        "category": "Added",
                        "text": "Added guts contest features.",
                        "notes": [],
                    },
                    {"category": "Added", "text": "Added problem tags.", "notes": []},
                    {
                        "category": "Added",
                        "text": "Added hover-growable elements.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Started contest rating algorithm.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Minor color modifications.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Problem edit and create quality of life updates.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed bug with Filter by category.",
                        "notes": [],
                    },
                ],
            },
            {
                "label": "23.12.2",
                "items": [
                    {
                        "category": "Added",
                        "text": "Started making Math Gym, added colorful gradients.",
                        "notes": [
                            "Global Problems",
                            "POTD Lists",
                            "POTD Leaderboard",
                            "Mental math practice",
                        ],
                    },
                    {
                        "category": "Added",
                        "text": "Added a search by problem title feature with fuzzy search.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added ranking medals beside top five users.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Improved problem icons, added an attempted icon.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Split user profiles into user-info and quick stats.",
                        "notes": [],
                    },
                ],
            },
            {
                "label": "23.12.3",
                "items": [
                    {
                        "category": "Added",
                        "text": "Added a gradient aesthetic for top five users in user-info.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added a multi-select search by tags feature for problems.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added all CEMC PCF problems.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added next/prev button for problems in a contest, such as AMC.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added search by users and rankings page by 50.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added site tester permission, improved team algorithms, added team features.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Improved problem search UI.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Vastly improved account email confirmation UI.",
                        "notes": [],
                    },
                ],
            },
        ],
    },
    {
        "version": "23.11",
        "title": "Official Release",
        "date_display": "November 1, 2023",
        "year": 2023,
        "headline": "",
        "groups": [
            {
                "label": "23.11.1",
                "items": [
                    {
                        "category": "Improved",
                        "text": "Performance updates on redirects.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Backend NGINX and server optimizations.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Repaired broken AIME problems.",
                        "notes": [],
                    },
                ],
            },
            {
                "label": "23.11.2",
                "items": [
                    {
                        "category": "Added",
                        "text": "Added basic and advanced user statistics.",
                        "notes": [
                            "Basic stats: join date, problems solved and points.",
                            "Advanced stats: everything else, such as total submissions.",
                        ],
                    },
                    {
                        "category": "Improved",
                        "text": "Balanced out the efficiency statistic by adding weightings and more factors.",
                        "notes": [],
                    },
                ],
            },
            {
                "label": "23.11.3",
                "items": [
                    {
                        "category": "Added",
                        "text": "Added global and public submission viewing.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Quality of life updates.",
                        "notes": [
                            "Separate contest rankings.",
                            "Minor positioning fixes.",
                            "Color modifications.",
                        ],
                    },
                    {
                        "category": "Fixed",
                        "text": "Bug fixes.",
                        "notes": [
                            "Fixed installer bugs.",
                            "Fixed contest related bugs.",
                            "Fixed backend bugs.",
                        ],
                    },
                    {
                        "category": "Changed",
                        "text": "Security updates.",
                        "notes": [
                            "Updated <code>requirements.txt</code>.",
                            "Updated module versions.",
                            "Improved helper functions.",
                        ],
                    },
                ],
            },
            {
                "label": "23.11.4",
                "items": [
                    {
                        "category": "Added",
                        "text": "Added specific submission viewing for problems and contests.",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "Huge performance update with SQL query optimizations.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Admin related updates involving submissions.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Minor UI fix with login page, register page, and problems page.",
                        "notes": [],
                    },
                ],
            },
        ],
    },
    {
        "version": "23.10",
        "title": "Beta Release",
        "date_display": "October 1, 2023",
        "year": 2023,
        "headline": "",
        "groups": [
            {
                "label": "23.10.1",
                "items": [
                    {
                        "category": "Improved",
                        "text": "General UI improvements.",
                        "notes": [],
                    },
                    {"category": "Improved", "text": "Performance updates.", "notes": []},
                    {
                        "category": "Changed",
                        "text": "Formatting and alert/warning design changes.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Fixed contest system and API.",
                        "notes": [],
                    },
                ],
            },
            {
                "label": "23.10.2",
                "items": [
                    {
                        "category": "Added",
                        "text": "Added virtual and post-contest solving.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Permanently changed domain to <a href=\"https://www.topsoj.com\">https://www.topsoj.com/</a>.",
                        "notes": [],
                    },
                    {
                        "category": "Changed",
                        "text": "Edited alerts and cards related to contest.",
                        "notes": [],
                    },
                    {
                        "category": "Fixed",
                        "text": "Repaired broken problems.",
                        "notes": [],
                    },
                ],
            },
            {
                "label": "23.10.3",
                "items": [
                    {
                        "category": "Added",
                        "text": "Added a submission limit to current contests; past contests do not have this limit.",
                        "notes": [],
                    },
                    {
                        "category": "Added",
                        "text": "Added an efficiency statistic for users (renamed to General Rating in version 24.1).",
                        "notes": [],
                    },
                    {
                        "category": "Improved",
                        "text": "UX and UI improvements related to rankings and scoreboard.",
                        "notes": [],
                    },
                ],
            },
        ],
    },
    {
        "version": "23.9",
        "title": "Alpha Release",
        "date_display": "September 16, 2023",
        "year": 2023,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {"category": "Added", "text": "Initial public release.", "notes": []},
                ],
            }
        ],
    },
    {
        "version": "1.0",
        "title": "Raw Creation",
        "date_display": "July 27, 2023",
        "year": 2023,
        "headline": "",
        "groups": [
            {
                "label": None,
                "items": [
                    {
                        "category": "Added",
                        "text": "Initial private release (first domain).",
                        "notes": [],
                    },
                ],
            }
        ],
    },
]


def releaseYears():
    """Distinct release years, newest first, for the jump navigation."""
    years = []
    for release in RELEASES:
        if release["year"] not in years:
            years.append(release["year"])
    return years


def categoryCounts():
    """Total item count per category across every release."""
    counts = {name: 0 for name in CATEGORIES}
    for release in RELEASES:
        for group in release["groups"]:
            for item in group["items"]:
                if item["category"] in counts:
                    counts[item["category"]] += 1
    return counts


def totalItems():
    """Total number of individual changelog entries."""
    return sum(categoryCounts().values())
