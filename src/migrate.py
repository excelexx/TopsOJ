"""Utility script for one-off maintenance tasks.

This migration performs five corrective actions:

1. Reset passwords for a set of team accounts based on their e-mail
   address and report the new passwords.
2. Tidy up the rotated application logs by correcting common
   misspellings of "tokenization" that were accidentally introduced while
   logging errors.
3. Award a one-point bonus to contest users who submitted a specific
   value for a specific problem in a specific contest.
4. Mark all existing users as verified.
5. Seed the new team tables with the content currently defined in the
   team HTML template.

Run this script from the project root once to apply the fixes::

    python -m migrate --yes

Use ``--database`` to override the default database location when
necessary.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from pathlib import Path
from typing import List, Optional, Sequence

COURSE_SEED_DATA = [
    {
        "course": {
            "id": "pre-algebra",
            "name": "Pre-Algebra",
            "slug": "pre-algebra",
            "public": True,
            "summary_md": (
                "Build confidence with arithmetic, fractions, and foundational algebra skills."
            ),
            "summary_html": (
                "<p>Build confidence with arithmetic, fractions, and foundational algebra skills.</p>"
            ),
            "description_md": (
                "Pre-Algebra prepares you for algebra by reviewing number sense, "
                "fractions, decimals, percents, and basic equations."
            ),
            "description_html": (
                "<p>Pre-Algebra prepares you for algebra by reviewing number sense, "
                "fractions, decimals, percents, and basic equations.</p>"
            ),
        },
        "modules": [
            {
                "id": "numbers-operations",
                "title": "Numbers & Operations",
                "lessons": [
                    {
                        "id": "integers",
                        "title": "Integers and Number Lines",
                        "content_md": (
                            "Review positive and negative integers, ordering, and absolute value."
                        ),
                        "content_html": (
                            "<p>Review positive and negative integers, ordering, "
                            "and absolute value.</p>"
                        ),
                    },
                    {
                        "id": "fractions-decimals",
                        "title": "Fractions, Decimals, and Percents",
                        "content_md": (
                            "Convert between fractions, decimals, and percents and "
                            "solve real-world problems."
                        ),
                        "content_html": (
                            "<p>Convert between fractions, decimals, and percents and "
                            "solve real-world problems.</p>"
                        ),
                    },
                ],
            },
            {
                "id": "intro-equations",
                "title": "Intro to Equations",
                "lessons": [
                    {
                        "id": "one-step",
                        "title": "One-Step Equations",
                        "content_md": (
                            "Solve equations using inverse operations and check your work."
                        ),
                        "content_html": (
                            "<p>Solve equations using inverse operations and check your work.</p>"
                        ),
                    }
                ],
            },
        ],
    },
    {
        "course": {
            "id": "algebra-basics",
            "name": "Algebra Basics",
            "slug": "algebra-basics",
            "public": True,
            "summary_md": "Practice linear equations, expressions, and graphing fundamentals.",
            "summary_html": (
                "<p>Practice linear equations, expressions, and graphing fundamentals.</p>"
            ),
            "description_md": (
                "Strengthen your algebra foundation with expressions, equations, "
                "and proportional reasoning."
            ),
            "description_html": (
                "<p>Strengthen your algebra foundation with expressions, equations, "
                "and proportional reasoning.</p>"
            ),
        },
        "modules": [
            {
                "id": "expressions",
                "title": "Expressions",
                "lessons": [
                    {
                        "id": "simplify",
                        "title": "Simplifying Expressions",
                        "content_md": (
                            "Combine like terms and use the distributive property."
                        ),
                        "content_html": (
                            "<p>Combine like terms and use the distributive property.</p>"
                        ),
                    },
                    {
                        "id": "evaluate",
                        "title": "Evaluating Expressions",
                        "content_md": (
                            "Substitute values into expressions and compute the result."
                        ),
                        "content_html": (
                            "<p>Substitute values into expressions and compute the result.</p>"
                        ),
                    },
                ],
            },
            {
                "id": "linear-equations",
                "title": "Linear Equations",
                "lessons": [
                    {
                        "id": "two-step",
                        "title": "Two-Step Equations",
                        "content_md": (
                            "Solve equations that require two inverse operations."
                        ),
                        "content_html": (
                            "<p>Solve equations that require two inverse operations.</p>"
                        ),
                    }
                ],
            },
        ],
    },
    {
        "course": {
            "id": "geometry-intro",
            "name": "Intro to Geometry",
            "slug": "geometry-intro",
            "public": True,
            "summary_md": "Explore shapes, angles, perimeter, area, and volume.",
            "summary_html": "<p>Explore shapes, angles, perimeter, area, and volume.</p>",
            "description_md": (
                "Learn the building blocks of geometry with shapes, angles, and "
                "measurement skills."
            ),
            "description_html": (
                "<p>Learn the building blocks of geometry with shapes, angles, and "
                "measurement skills.</p>"
            ),
        },
        "modules": [
            {
                "id": "shapes",
                "title": "Shapes and Angles",
                "lessons": [
                    {
                        "id": "angles",
                        "title": "Angle Types",
                        "content_md": (
                            "Identify acute, right, obtuse, and straight angles."
                        ),
                        "content_html": (
                            "<p>Identify acute, right, obtuse, and straight angles.</p>"
                        ),
                    },
                    {
                        "id": "triangles",
                        "title": "Triangles",
                        "content_md": (
                            "Classify triangles by sides and angles and apply triangle facts."
                        ),
                        "content_html": (
                            "<p>Classify triangles by sides and angles and apply triangle facts.</p>"
                        ),
                    },
                ],
            },
            {
                "id": "measurement",
                "title": "Measurement",
                "lessons": [
                    {
                        "id": "perimeter-area",
                        "title": "Perimeter and Area",
                        "content_md": (
                            "Calculate perimeter and area for rectangles and triangles."
                        ),
                        "content_html": (
                            "<p>Calculate perimeter and area for rectangles and triangles.</p>"
                        ),
                    }
                ],
            },
        ],
    },
]

COURSE_METADATA_ROOT = Path("metadata/courses")

TEAM_SECTIONS = (
    {"slug": "executive-directors", "name": "Executive Directors"},
    {"slug": "directors", "name": "Directors"},
    {"slug": "devs", "name": "Developers"},
    {"slug": "psetters", "name": "Problem Setters"},
    {"slug": "ptesters", "name": "Problem Testers"},
    {"slug": "marketers", "name": "Marketers+"},
)

TEAM_MEMBERS = (
    {
        "section": "executive-directors",
        "name": "Jerry Li",
        "birth_year": 2008,
        "tops_username": "fireheartjerry",
        "discord_username": "acidstar.com",
        "linkedin_url": "https://www.linkedin.com/in/jerry-li-366779281/",
        "additional_info": (
            "I enjoy competitive math, programming, and physics. I also like playing basketball!!"
        ),
        "roles": ["Founder", "Executive Director", "Lead Developer"],
        "flex_items": [
            "Founder of TopsOJ",
            "2x AIME Qual",
            "USACO - Gold",
            "PhysicsBowl 2024 - Top 7 Globally",
        ],
    },
    {
        "section": "executive-directors",
        "name": "Jerry Yang",
        "birth_year": 2008,
        "tops_username": "qgek",
        "discord_username": "qgek",
        "linkedin_url": "https://www.linkedin.com/in/jerry-yang-842353252/",
        "additional_info": (
            "Hi! I'm Jerry Yang; I love math and the challenge and thrill it gives. I'm also a "
            "formula 1 fan, gamer, and poker enthusiast. Just a teenager here to enjoy the ride "
            "and keep learning along the way."
        ),
        "roles": ["Founder", "Executive Director", "Problem Setter", "Problem Tester"],
        "flex_items": [
            "Founder of TopsOJ",
            "AMC 10 2023 - 136.5 and 138",
            "AMC 12 2024 - 139.5 and 126",
            "AIME II 2025 - 12",
            "USAMO 2025",
        ],
    },
    {
        "section": "executive-directors",
        "name": "Alex Zhang",
        "birth_year": 2008,
        "tops_username": "excelex",
        "discord_username": "excelex",
        "linkedin_url": "https://www.linkedin.com/in/alexander-zhang-24b0ab2a3/",
        "additional_info": (
            "Aside from math, music is a big part of my life, and I can be seen walking around "
            "Toronto vibing to Taylor Swift. I have been enjoying singing and playing the violin "
            "for many years and have been in all sorts of ensembles, including an acapella club."
        ),
        "roles": ["Founder", "Executive Director", "Problem Setter", "Marketer"],
        "flex_items": [
            "Founder of TopsOJ",
            "AMC 12A 2024 - 127.5",
            "AIME I 2025 - 11",
            "USAMO 2025",
            "2x DECA International Finalist",
        ],
    },
    {
        "section": "directors",
        "name": "Ansh Agarwal",
        "birth_year": 2008,
        "tops_username": "Munch",
        "discord_username": "lifewrath",
        "additional_info": "Nickname: munch",
        "roles": ["Director", "Problem Setter", "Problem Tester"],
        "flex_items": [
            "AMC 10A 2022 - 120",
            "5x AIME Qual",
            "AMC 12A 2024 - 127.5",
            "AIME I 2023 - 7",
            "AIME II 2024 - 8",
            "AIME I 2025 - 10",
            "CMO and APMO 2025",
            "CMO 2024 - Top Quartile",
            "Euclid 2024 - 96",
            "CSMC 2024 - 59/60",
            "AMC 8 2022 - Perfect Score",
        ],
    },
    {
        "section": "directors",
        "name": "Joshua Liu",
        "birth_year": 2010,
        "tops_username": "_blobheart_",
        "discord_username": "joshylikesmath",
        "additional_info": (
            "Math is hard, and life is hard. Therefore math is life!\n"
            "If a geo problem exists, I will coordbash it."
        ),
        "roles": ["Director", "Problem Setter", "Problem Tester"],
        "flex_items": [
            "2x AMC 10 Perfect Score",
            "5x AIME Qual",
            "3x MATHCOUNTS National Qualifier",
            "AIME I 2024 - 13",
            "USAJMO - Honorable Mention",
        ],
    },
    {
        "section": "devs",
        "name": "Jonathan Wu",
        "school": "Harvard University (USA)",
        "tops_username": "jdabtieu",
        "additional_info": "ctf ctf ctf\nCurrently looking for summer 2025 internships",
        "roles": ["Honorary Developer"],
        "flex_items": [
            "1st place (perfect) in multiple waterloo contests",
            "Accepted into Harvard",
        ],
    },
    {
        "section": "devs",
        "name": "NY0",
        "tops_username": "NY0",
        "discord_username": "n.y0",
        "additional_info": "Something interesting",
        "roles": ["Part Time Developer"],
        "flex_items": [
            "1st place in provicincial grade for various math and CS competitions.",
        ],
    },
    {
        "section": "devs",
        "name": "Jikai Jerry Chen",
        "school": "Lauremont School",
        "tops_username": "Jerrychenjikai",
        "additional_info": (
            "Wants to get better at math, coding, badminton and ... basically everything\n"
            "Plz DP be kind to me..."
        ),
        "roles": ["Lead Developer"],
        "flex_items": [
            "Cayley 2024 Perfect Score",
            "Euclid 2024 83/100",
            "AIME 2024 6",
            "AIME I 2025 10",
            "CCC Junior 2023 Perfect Score",
            "USACO 2025 silver",
            "CISAA 2023 JR badminton boys doubles silver",
            "Coding Profile: https://medium.com/@jerry_chenjikai",
        ],
    },
    {
        "section": "psetters",
        "name": "Ming Yang",
        "birth_year": 2007,
        "tops_username": "awesomeming327",
        "discord_username": "ming327",
        "additional_info": 'I say "xooks" at least 15 times a day.\nXooks.',
        "roles": ["Lead Problem Setter", "Problem Tester"],
        "flex_items": [
            "IMO 2023 - Silver",
            "IMO 2024 - Silver",
            "APMO 2023 - Silver",
            "APMO 2024 - Silver",
            "USAMO 2023 - Honourable Mention",
            "CMO 2023 - Honourable Mention",
            "CMO 2024 - Bronze Medal (3rd place)",
            "2x COMC Perfect Score",
            "AIME 2022 - 14",
            "2021 AMC 10 - Perfect Score",
        ],
    },
    {
        "section": "psetters",
        "name": "Victor Wen",
        "school": "St. Roberts CHS (Canada)",
        "tops_username": "pro37_497",
        "discord_username": "pro37497",
        "additional_info": "I play badminton and grind apex >~<\nIf fish could fly then I'll be good at math",
        "roles": ["Problem Setter", "Problem Tester"],
        "flex_items": [
            "AIME II 2025 - 8",
            "COMC 2024 - 56.5 (Honourable Mention and CMOQR)",
            "CIMC 2024 - Group III HR",
        ],
    },
    {
        "section": "psetters",
        "name": "Lucas Hao Sun",
        "birth_year": 2010,
        "school": "St. Roberts CHS (Canada)",
        "tops_username": "htoshiro",
        "discord_username": "rizzilinguini",
        "additional_info": (
            "I play piano and badminton! (I also really really like chem) "
            "DMOJ: https://dmoj.ca/user/htoshiro"
        ),
        "roles": ["Problem Setter", "Problem Tester"],
        "flex_items": [
            "USACO - Gold",
            "AIME II 2025 - 8",
        ],
    },
    {
        "section": "psetters",
        "name": "Jacob Lu",
        "birth_year": 2007,
        "school": "Earl Haig S.S. (Canada)",
        "tops_username": "JacobLu",
        "discord_username": "modern_cat_hastag_3557",
        "additional_info": (
            "Outside of competitive math, I am heavily involved in music, having an ARCT Diploma "
            "in Piano Performance and being part of a choir that won a provincial music festival."
        ),
        "roles": ["Problem Setter", "Problem Tester"],
        "flex_items": [
            "Euclid 2024 - 86",
            "Hypatia 2024 - 34",
            "CTMC 2nd Place",
            "Won several hackathons",
        ],
    },
    {
        "section": "psetters",
        "name": "Jessica Pu",
        "birth_year": 2009,
        "school": "St. Roberts CHS (Canada)",
        "tops_username": "acise",
        "discord_username": "acise",
        "additional_info": "Blueberries are cool!",
        "roles": ["Problem Setter", "Problem Tester"],
        "flex_items": [
            "AIME Qualifier",
            "AMC 10B, 2023, 115.5, Distinction",
        ],
    },
    {
        "section": "psetters",
        "name": "Tom Sharma",
        "birth_year": 2008,
        "country": "Canada",
        "tops_username": "botman",
        "additional_info": (
            "Gaming.\nIn time of difficulties, we must not lose sight of our achievements."
        ),
        "roles": ["Problem Setter"],
        "flex_items": [
            "USACO - Gold",
            "Fryer 2022 - Perfect Score",
            "AMC 10B 2023 - 139.5",
            "AIME II 2024 - 8",
            "Peak Immortal 2 rank in valorant",
        ],
    },
    {
        "section": "psetters",
        "name": "Math645",
        "birth_year": 2011,
        "school": "Evergreen Middle School (Redmond, Washington)",
        "tops_username": "Math645",
        "discord_username": "royalstar120.",
        "additional_info": "I like competition math, competitive coding, and playing chess.",
        "roles": ["Problem Setter", "Problem Tester"],
        "flex_items": [
            "AMC 10B 2024 - 118.5",
            "AIME II 2025 - 8",
            "USACO Silver",
            "Top 56 at Mathcounts Nationals 2025",
        ],
    },
    {
        "section": "psetters",
        "name": "Mohan Dixit",
        "birth_year": 2008,
        "school": "Bur Oak S.S. (Canada)",
        "tops_username": "mdixit1",
        "discord_username": "sudni",
        "additional_info": "Locked in on Fifa",
        "roles": ["Problem Setter", "Problem Tester"],
        "flex_items": [
            "Honor Roll in multiple CEMC contests",
            "Honor Roll in CCC",
            "COMC honor distinction",
            "Legendary 3 in FC Mobile",
        ],
    },
    {
        "section": "psetters",
        "name": "Kevin Yang",
        "birth_year": 2008,
        "school": "St. Roberts CHS (Canada)",
        "tops_username": "wot",
        "discord_username": "dagalaxycosmo",
        "linkedin_url": "https://www.linkedin.com/in/kevin-yang-069352255/",
        "additional_info": "Apart from math, I also enjoy coding, badminton and piano.",
        "roles": ["Problem Setter", "Problem Tester"],
        "flex_items": [
            "AIME 2025 - 8",
            "Cayley 2024 - Perfect Score",
            "Fryer 2024 - 36/40",
            "CCC Junior 2024 - Perfect Score",
        ],
    },
    {
        "section": "psetters",
        "name": "Nathan Yang",
        "birth_year": 2008,
        "school": "St. Roberts CHS (Canada)",
        "tops_username": "n6than",
        "discord_username": "nvthzn",
        "linkedin_url": "https://www.linkedin.com/in/nathan-yang-7627492a0/",
        "additional_info": (
            "IB student, Executive at St. Robert Math Club and Debate Club, played hockey for 10 "
            "years, debated competitively for 4 years, tutor younger students in mathematics and "
            "english"
        ),
        "roles": ["Problem Setter", "Problem Tester"],
        "flex_items": [
            "CMO 2024",
            "Fermat 2024 - Perfect Score",
            "Euclid 2024 - Group III HR",
            "5x AMC HR",
            "DECA ICDC Qualifier, Provincial Champion",
        ],
    },
    {
        "section": "psetters",
        "name": "Owen Qu",
        "birth_year": 2008,
        "school": "West Point Grey Academy (Vancouver, Canada)",
        "tops_username": "[placeholder]",
        "discord_username": "megacheese",
        "linkedin_url": "https://www.linkedin.com/in/owen-qu-7469032ba/",
        "additional_info": "I like history about as much as I like math and computer science",
        "roles": ["Problem Setter", "Problem Tester"],
        "flex_items": [
            "USACO - Platinum",
            "USAMO 2025",
            "AIME I 2025 - 12",
            "COMC - Provincial 3rd Place",
        ],
    },
    {
        "section": "psetters",
        "name": "Leo Wu",
        "birth_year": 2009,
        "school": "Bayview Secondary School (Canada)",
        "tops_username": "lw202277",
        "discord_username": "lw202277",
        "additional_info": (
            "Math is my life! I grind math as if it were my part time job, spending a couple hours "
            "a day solving problems. Outside of olympiad math, I enjoy playing the piano, swimming "
            "for leisure, and hanging out with friends."
        ),
        "roles": ["Problem Setter", "Problem Tester"],
        "flex_items": [
            "USAJMO 2024 - Honourable Mention",
            "USAJMO 2025",
            "CMO 2024",
            "CMO 2025",
            "ARML 2024 - Tiebreaker Qualifier",
            "HMMT Nov 2024 - 2nd place",
            "2x AMC 10 Perfect Score",
        ],
    },
    {
        "section": "ptesters",
        "name": "Bailey Min",
        "birth_year": 2008,
        "school": "Marc Garneau C.I. (Canada)",
        "tops_username": "Cheese_is_good",
        "discord_username": "cheese_isgood",
        "additional_info": (
            "I do anywhere from 1-6 hours of math a day depending on how motivated I am at that "
            "moment. I also do CS (this one's definitely a work in progress), play guitar, "
            "beatbox, snowboard, and talk about cheese slightly more than the average person."
        ),
        "roles": ["Problem Tester"],
        "flex_items": [
            "3x AIME Qual",
            "AIME II 2024 - 6",
            "AIME II 2025 - 7",
            "CMO 2025",
            "Pascal 2023 - Top 20",
        ],
    },
    {
        "section": "ptesters",
        "name": "Eric Ning",
        "birth_year": 2008,
        "school": "William Lyon Mackenzie C.I. (Canada)",
        "tops_username": "ninja888",
        "discord_username": "ninja888",
        "additional_info": "(failing) on the math / competitive programming / chess grind",
        "roles": ["Problem Tester"],
        "flex_items": [
            "COMC 2022 - 68/80",
            "CSMC 2023 - 50/60",
            "AMC 10A/B 2023 - 120+",
            "Fermat 2024 - Perfect Score",
        ],
    },
    {
        "section": "ptesters",
        "name": "Daniel Chen",
        "birth_year": 2006,
        "school": "University of Waterloo (Canada)",
        "tops_username": "get-isekaid-by-truck-kun",
        "additional_info": "I like physics",
        "roles": ["Problem Tester"],
        "flex_items": [
            "USAMO bronze",
            "CMO top quartile",
            "IYPT training camp invitee (top 18)",
            "Two-time IPHO camp invitee",
        ],
    },
    {
        "section": "ptesters",
        "name": "Kaden Wu",
        "birth_year": 2010,
        "tops_username": "MoonCaller27",
        "discord_username": "mooncaller27",
        "additional_info": (
            "I like to play basketball, do comp math and programming. I am also a very avid "
            "trombonist and enjoy ethical hacking."
        ),
        "roles": ["Problem Tester"],
        "flex_items": [
            "AMC 10 DHR",
            "AIME - 10",
            "4x AIME Qual",
            "Multiple 1st and 2nd places in CTF comps",
            "CyberPatriot 9th place nationally",
        ],
    },
    {
        "section": "marketers",
        "name": "Lucas Fang",
        "birth_year": 2009,
        "school": "St Roberts CHS (Canada)",
        "tops_username": "lucas",
        "discord_username": "luckuso",
        "additional_info": (
            "Taylor Swift on top.\n"
            "Success is one percent inspiration, 98 percent perspiration, and 2 percent attention "
            "to detail."
        ),
        "roles": ["Marketer", "Poster Designer"],
        "flex_items": [
            "Been on a reality TV show before",
        ],
    },
    {
        "section": "marketers",
        "name": "Elizabeth Soutchanski",
        "birth_year": 2008,
        "tops_username": "lizzybear",
        "discord_username": "dinosaeur",
        "additional_info": (
            "Looking forward to competing at SLC again this year! I've participated in a variety "
            "of other competitions in my school career, including the Bow Seat Ocean Awareness "
            "Art Contest last year, and doing the Junior Breakthrough Contest three years in a "
            "row, submitting a high effort digitally hand drawn animation each time. Furthermore, "
            "I've participated in business and other STEM competitions, including attending the "
            "national FUSE business competition in eight grade. In my free time, I enjoy "
            "volunteering at a hospital and utilizing my marketing skills in general. :)\n"
            "\"Know all the theories, master all the techniques, but as you touch a human soul be "
            "just another human soul .\" -Carl Jung"
        ),
        "roles": ["Marketer", "Graphic Designer"],
        "flex_items": [
            "HOSA ILC 2023",
            "Art Flex: https://lizzysart.carrd.co/",
        ],
    },
    {
        "section": "marketers",
        "name": "Swapnil Kabir",
        "birth_year": 2008,
        "school": "Marc Garneau C.I. (Canada)",
        "tops_username": "swapnilkabir",
        "discord_username": "frenchpeppa",
        "additional_info": (
            "I tend to gravitate towards the social sciences: history, geography, economics, "
            "politics, and the like. Maybe that's because most of my family are MPs.\n"
            "\"Geography has made us neighbours. History has made us friends. Economics has made "
            "us partners. And necessity has made us allies.\" - John F. Kennedy, Address Before "
            "the Canadian Parliament"
        ),
        "roles": ["Marketer", "Outreach Manager"],
        "flex_items": [
            "2x DECA International Finalist",
        ],
    },
    {
        "section": "marketers",
        "name": "Maxim Mohareb",
        "birth_year": 2008,
        "school": "Marc Garneau C.I. (Canada)",
        "tops_username": "Retix",
        "discord_username": "retix_",
        "additional_info": "If Napoleon had time to author math proofs while conquering Europe, why can't you?",
        "roles": ["Founder"],
        "flex_items": [
            "Founder of TopsOJ",
        ],
    },
)


# ---------------------------------------------------------------------------
# SQLite helpers
# ---------------------------------------------------------------------------


def connect(database: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(database))
    connection.row_factory = sqlite3.Row
    return connection


# ---------------------------------------------------------------------------
# Course schema and seed data
# ---------------------------------------------------------------------------


def _table_columns(conn: sqlite3.Connection, table: str) -> set[str]:
    rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {row["name"] for row in rows}


def _add_column_if_missing(
    conn: sqlite3.Connection, table: str, column: str, definition: str
) -> bool:
    columns = _table_columns(conn, table)
    if column in columns:
        return False
    conn.execute(f"ALTER TABLE {table} ADD COLUMN {definition}")
    return True


def ensure_course_tables(conn: sqlite3.Connection) -> List[str]:
    statements = [
        (
            "CREATE TABLE IF NOT EXISTS courses ("
            "id varchar(64) PRIMARY KEY NOT NULL, "
            "name varchar(256) NOT NULL, "
            "slug varchar(128), "
            "public boolean NOT NULL DEFAULT(0), "
            "summary_md text, "
            "summary_html text, "
            "description_md text, "
            "description_html text, "
            "date_created datetime NOT NULL DEFAULT(datetime('now')), "
            "date_updated datetime"
            ")"
        ),
        (
            "CREATE TABLE IF NOT EXISTS course_modules ("
            "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
            "course_id varchar(64) NOT NULL, "
            "title varchar(256) NOT NULL, "
            "slug varchar(128), "
            "position integer NOT NULL DEFAULT(0), "
            "public boolean NOT NULL DEFAULT(0), "
            "date_created datetime NOT NULL DEFAULT(datetime('now')), "
            "date_updated datetime, "
            "FOREIGN KEY (course_id) REFERENCES courses(id)"
            ")"
        ),
        (
            "CREATE TABLE IF NOT EXISTS course_lessons ("
            "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
            "course_id varchar(64) NOT NULL, "
            "module_id integer, "
            "title varchar(256) NOT NULL, "
            "slug varchar(128), "
            "content_md text NOT NULL DEFAULT(''), "
            "content_html text NOT NULL DEFAULT(''), "
            "position integer NOT NULL DEFAULT(0), "
            "public boolean NOT NULL DEFAULT(0), "
            "date_created datetime NOT NULL DEFAULT(datetime('now')), "
            "date_updated datetime, "
            "FOREIGN KEY (course_id) REFERENCES courses(id), "
            "FOREIGN KEY (module_id) REFERENCES course_modules(id)"
            ")"
        ),
        (
            "CREATE TABLE IF NOT EXISTS course_enrollments ("
            "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
            "course_id varchar(64) NOT NULL, "
            "user_id integer NOT NULL, "
            "status varchar(32) NOT NULL DEFAULT('active'), "
            "date_enrolled datetime NOT NULL DEFAULT(datetime('now')), "
            "FOREIGN KEY (course_id) REFERENCES courses(id), "
            "FOREIGN KEY (user_id) REFERENCES users(id), "
            "UNIQUE (course_id, user_id)"
            ")"
        ),
        (
            "CREATE TABLE IF NOT EXISTS course_progress ("
            "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
            "course_id varchar(64) NOT NULL, "
            "module_id integer, "
            "lesson_id integer, "
            "user_id integer NOT NULL, "
            "status varchar(32) NOT NULL DEFAULT('not_started'), "
            "progress_percent integer NOT NULL DEFAULT(0), "
            "last_viewed datetime, "
            "updated_at datetime NOT NULL DEFAULT(datetime('now')), "
            "FOREIGN KEY (course_id) REFERENCES courses(id), "
            "FOREIGN KEY (module_id) REFERENCES course_modules(id), "
            "FOREIGN KEY (lesson_id) REFERENCES course_lessons(id), "
            "FOREIGN KEY (user_id) REFERENCES users(id)"
            ")"
        ),
        (
            "CREATE TABLE IF NOT EXISTS course_resources ("
            "id integer PRIMARY KEY AUTOINCREMENT NOT NULL, "
            "course_id varchar(64) NOT NULL, "
            "lesson_id integer, "
            "name varchar(256) NOT NULL, "
            "resource_type varchar(64) NOT NULL DEFAULT('link'), "
            "url text, "
            "position integer NOT NULL DEFAULT(0), "
            "public boolean NOT NULL DEFAULT(1), "
            "date_created datetime NOT NULL DEFAULT(datetime('now')), "
            "FOREIGN KEY (course_id) REFERENCES courses(id), "
            "FOREIGN KEY (lesson_id) REFERENCES course_lessons(id)"
            ")"
        ),
    ]
    for statement in statements:
        conn.execute(statement)

    altered_tables: List[str] = []
    if _add_column_if_missing(conn, "courses", "summary_md", "summary_md text"):
        altered_tables.append("courses.summary_md")
    if _add_column_if_missing(conn, "courses", "summary_html", "summary_html text"):
        altered_tables.append("courses.summary_html")
    if _add_column_if_missing(conn, "courses", "description_md", "description_md text"):
        altered_tables.append("courses.description_md")
    if _add_column_if_missing(conn, "courses", "description_html", "description_html text"):
        altered_tables.append("courses.description_html")
    if _add_column_if_missing(conn, "courses", "slug", "slug varchar(128)"):
        altered_tables.append("courses.slug")
    if _add_column_if_missing(conn, "course_lessons", "course_id", "course_id varchar(64)"):
        altered_tables.append("course_lessons.course_id")
    if _add_column_if_missing(conn, "course_resources", "course_id", "course_id varchar(64)"):
        altered_tables.append("course_resources.course_id")
    if _add_column_if_missing(conn, "course_resources", "lesson_id", "lesson_id integer"):
        altered_tables.append("course_resources.lesson_id")

    conn.execute("CREATE INDEX IF NOT EXISTS idx_courses_public ON courses(public)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_courses_slug ON courses(slug)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_course_modules_slug ON course_modules(slug)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_course_lessons_slug ON course_lessons(slug)")
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_course_progress_user_course "
        "ON course_progress(user_id, course_id)"
    )
    conn.execute(
        "CREATE INDEX IF NOT EXISTS idx_course_progress_user_lesson "
        "ON course_progress(user_id, lesson_id)"
    )
    return altered_tables


def _write_course_metadata(course_id: str, course: dict) -> None:
    course_dir = COURSE_METADATA_ROOT / course_id
    course_dir.mkdir(parents=True, exist_ok=True)
    (course_dir / "summary.md").write_text(course["summary_md"], encoding="utf-8")
    (course_dir / "summary.html").write_text(course["summary_html"], encoding="utf-8")
    (course_dir / "description.md").write_text(course["description_md"], encoding="utf-8")
    (course_dir / "description.html").write_text(course["description_html"], encoding="utf-8")


def _write_course_structure(course_id: str, modules: list[dict]) -> None:
    structure = {"modules": []}
    for module_index, module in enumerate(modules, start=1):
        module_entry = {
            "id": module["id"],
            "title": module["title"],
            "order": module_index,
            "published": True,
            "lessons": [],
        }
        for lesson_index, lesson in enumerate(module.get("lessons", []), start=1):
            module_entry["lessons"].append(
                {
                    "id": lesson["id"],
                    "title": lesson["title"],
                    "order": lesson_index,
                    "published": True,
                    "content_md": lesson["content_md"],
                    "content_html": lesson["content_html"],
                    "resources": [],
                }
            )
        structure["modules"].append(module_entry)
    structure_path = COURSE_METADATA_ROOT / course_id / "structure.json"
    structure_path.write_text(json.dumps(structure, indent=2), encoding="utf-8")


def seed_courses(conn: sqlite3.Connection) -> List[str]:
    seeded: List[str] = []
    for package in COURSE_SEED_DATA:
        course = package["course"]
        course_id = course["id"]
        exists = conn.execute(
            "SELECT 1 FROM courses WHERE id = ?",
            (course_id,),
        ).fetchone()
        if exists:
            continue
        conn.execute(
            (
                "INSERT INTO courses "
                "(id, name, slug, public, summary_md, summary_html, description_md, "
                "description_html, date_created) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))"
            ),
            (
                course_id,
                course["name"],
                course["slug"],
                int(course["public"]),
                course["summary_md"],
                course["summary_html"],
                course["description_md"],
                course["description_html"],
            ),
        )
        modules = package.get("modules", [])
        for module_index, module in enumerate(modules, start=1):
            cursor = conn.execute(
                (
                    "INSERT INTO course_modules "
                    "(course_id, title, slug, position, public, date_created) "
                    "VALUES (?, ?, ?, ?, ?, datetime('now'))"
                ),
                (
                    course_id,
                    module["title"],
                    module["id"],
                    module_index,
                    1,
                ),
            )
            module_id = cursor.lastrowid
            for lesson_index, lesson in enumerate(module.get("lessons", []), start=1):
                conn.execute(
                    (
                        "INSERT INTO course_lessons "
                        "(course_id, module_id, title, slug, content_md, content_html, "
                        "position, public, date_created) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, datetime('now'))"
                    ),
                    (
                        course_id,
                        module_id,
                        lesson["title"],
                        lesson["id"],
                        lesson["content_md"],
                        lesson["content_html"],
                        lesson_index,
                        1,
                    ),
                )
        _write_course_metadata(course_id, course)
        _write_course_structure(course_id, modules)
        seeded.append(course_id)
    return seeded


# ---------------------------------------------------------------------------
# Team table seeding
# ---------------------------------------------------------------------------


def slugify(value: str) -> str:
    allowed = []
    for char in value.lower():
        if char.isalnum():
            allowed.append(char)
        elif char in {" ", "-", "_"}:
            allowed.append("-")
    slug = "".join(allowed).strip("-")
    while "--" in slug:
        slug = slug.replace("--", "-")
    return slug


def table_exists(conn: sqlite3.Connection, table: str) -> bool:
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table,),
    ).fetchone()
    return row is not None


def table_columns(conn: sqlite3.Connection, table: str) -> List[str]:
    return [row["name"] for row in conn.execute(f"PRAGMA table_info({table})")]


def upsert_by_slug(
    conn: sqlite3.Connection,
    table: str,
    slug_value: str,
    row: Dict[str, object],
) -> bool:
    columns = table_columns(conn, table)
    if "slug" not in columns:
        return False
    payload = {key: row[key] for key in columns if key in row}
    if not payload:
        return False
    exists = conn.execute(
        f"SELECT 1 FROM {table} WHERE slug = ?",
        (slug_value,),
    ).fetchone()
    if exists:
        update_columns = [col for col in payload.keys() if col != "slug"]
        if update_columns:
            assignments = ", ".join(f"{col} = ?" for col in update_columns)
            values = [payload[col] for col in update_columns]
            conn.execute(
                f"UPDATE {table} SET {assignments} WHERE slug = ?",
                (*values, slug_value),
            )
    else:
        columns_clause = ", ".join(payload.keys())
        placeholders = ", ".join("?" for _ in payload)
        conn.execute(
            f"INSERT INTO {table} ({columns_clause}) VALUES ({placeholders})",
            tuple(payload.values()),
        )
    return True


def upsert_by_member(
    conn: sqlite3.Connection,
    table: str,
    member_identifier: object,
    row: Dict[str, object],
) -> bool:
    columns = table_columns(conn, table)
    if "member_slug" in columns:
        key_column = "member_slug"
    elif "member_id" in columns:
        key_column = "member_id"
    else:
        return False
    payload = {key: row[key] for key in columns if key in row}
    if not payload:
        return False
    order_column = next(
        (name for name in ("sort_order", "display_order", "position") if name in columns),
        None,
    )
    identity_columns = [key_column]
    identity_values = [member_identifier]
    if order_column:
        identity_columns.append(order_column)
        identity_values.append(payload.get(order_column))
    elif "role" in columns and payload.get("role") is not None:
        identity_columns.append("role")
        identity_values.append(payload.get("role"))
    elif "item" in columns and payload.get("item") is not None:
        identity_columns.append("item")
        identity_values.append(payload.get("item"))
    elif "content" in columns and payload.get("content") is not None:
        identity_columns.append("content")
        identity_values.append(payload.get("content"))
    elif "name" in columns and payload.get("name") is not None:
        identity_columns.append("name")
        identity_values.append(payload.get("name"))
    where_clause = " AND ".join(f"{col} = ?" for col in identity_columns)
    existing = conn.execute(
        f"SELECT 1 FROM {table} WHERE {where_clause}",
        tuple(identity_values),
    ).fetchone()
    if existing:
        update_columns = [col for col in payload.keys() if col not in {key_column}]
        if update_columns:
            assignments = ", ".join(f"{col} = ?" for col in update_columns)
            values = [payload[col] for col in update_columns]
            conn.execute(
                f"UPDATE {table} SET {assignments} WHERE {where_clause}",
                (*values, *identity_values),
            )
    else:
        columns_clause = ", ".join(payload.keys())
        placeholders = ", ".join("?" for _ in payload)
        conn.execute(
            f"INSERT INTO {table} ({columns_clause}) VALUES ({placeholders})",
            tuple(payload.values()),
        )
    return True


def resolve_section_ids(conn: sqlite3.Connection) -> Dict[str, Optional[int]]:
    if not table_exists(conn, "team_sections"):
        return {}
    columns = set(table_columns(conn, "team_sections"))
    if "id" not in columns:
        return {}
    if "slug" in columns:
        rows = conn.execute("SELECT id, slug FROM team_sections").fetchall()
        return {row["slug"]: row["id"] for row in rows}
    if "name" in columns:
        rows = conn.execute("SELECT id, name FROM team_sections").fetchall()
        return {slugify(row["name"]): row["id"] for row in rows}
    return {}


def seed_team_tables(conn: sqlite3.Connection) -> Tuple[int, int, int, int]:
    if not (
        table_exists(conn, "team_sections")
        and table_exists(conn, "team_members")
        and table_exists(conn, "team_member_roles")
        and table_exists(conn, "team_member_flex_items")
    ):
        return 0, 0, 0, 0

    sections_seeded = 0
    members_seeded = 0
    roles_seeded = 0
    flex_seeded = 0

    for index, section in enumerate(TEAM_SECTIONS):
        row = {
            "slug": section["slug"],
            "name": section["name"],
            "title": section["name"],
            "label": section["name"],
            "sort_order": index,
            "display_order": index,
            "position": index,
        }
        if upsert_by_slug(conn, "team_sections", section["slug"], row):
            sections_seeded += 1

    section_id_lookup = resolve_section_ids(conn)
    member_slug_lookup: Dict[str, Optional[int]] = {}
    members_columns = set(table_columns(conn, "team_members"))
    member_id_column = "id" in members_columns

    for index, member in enumerate(TEAM_MEMBERS):
        slug = slugify(f"{member['section']}-{member['name']}")
        row = {
            "slug": slug,
            "name": member["name"],
            "section": member["section"],
            "section_slug": member["section"],
            "section_id": section_id_lookup.get(member["section"]),
            "birth_year": member.get("birth_year"),
            "school": member.get("school"),
            "country": member.get("country"),
            "tops_username": member.get("tops_username"),
            "discord_username": member.get("discord_username"),
            "linkedin_url": member.get("linkedin_url"),
            "additional_info": member.get("additional_info"),
            "sort_order": index,
            "display_order": index,
            "position": index,
        }
        if upsert_by_slug(conn, "team_members", slug, row):
            members_seeded += 1

        if member_id_column:
            row = conn.execute(
                "SELECT id FROM team_members WHERE slug = ?",
                (slug,),
            ).fetchone()
            member_slug_lookup[slug] = row["id"] if row else None

        member_identifier: object = slug
        if member_id_column and member_slug_lookup.get(slug) is not None:
            member_identifier = member_slug_lookup[slug]

        for role_index, role in enumerate(member["roles"]):
            role_row = {
                "member_slug": slug,
                "member_id": member_slug_lookup.get(slug),
                "role": role,
                "name": role,
                "sort_order": role_index,
                "display_order": role_index,
                "position": role_index,
            }
            if upsert_by_member(conn, "team_member_roles", member_identifier, role_row):
                roles_seeded += 1

        for flex_index, item in enumerate(member["flex_items"]):
            flex_row = {
                "member_slug": slug,
                "member_id": member_slug_lookup.get(slug),
                "item": item,
                "content": item,
                "sort_order": flex_index,
                "display_order": flex_index,
                "position": flex_index,
            }
            if upsert_by_member(
                conn,
                "team_member_flex_items",
                member_identifier,
                flex_row,
            ):
                flex_seeded += 1

    return sections_seeded, members_seeded, roles_seeded, flex_seeded


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------


def parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Ensure course schema exists and seed introductory course content.",
    )
    parser.add_argument(
        "--database",
        type=Path,
        default=Path("database.db"),
        help="Path to the SQLite database (default: database.db)",
    )
    parser.add_argument(
        "--yes",
        action="store_true",
        help="Skip the confirmation prompt.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> None:
    args = parse_args(argv)

    if not args.database.exists():
        raise SystemExit(f"Database not found: {args.database}")

    if not args.yes:
        response = input(
            "This migration will update the course schema and seed introductory courses. "
            "Continue? [y/N] "
        ).strip().lower()
        if response != "y":
            print("Aborting…")
            return

    with connect(args.database) as conn:
        altered_tables = ensure_course_tables(conn)
        if altered_tables:
            conn.commit()
            print("Updated course schema columns:")
            for column in altered_tables:
                print(f"  {column}")
        else:
            print("Course schema already up to date.")

        seeded_courses = seed_courses(conn)
        if seeded_courses:
            conn.commit()
            print("Seeded introductory courses:")
            for course_id in seeded_courses:
                print(f"  {course_id}")
        else:
            print("Introductory courses already seeded.")


if __name__ == "__main__":
    main()
