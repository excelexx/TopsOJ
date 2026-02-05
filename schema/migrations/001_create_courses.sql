CREATE TABLE IF NOT EXISTS courses (
    id varchar(64) PRIMARY KEY NOT NULL,
    name varchar(256) NOT NULL,
    slug varchar(128),
    public boolean NOT NULL DEFAULT(0),
    date_created datetime NOT NULL,
    date_updated datetime
);

CREATE TABLE IF NOT EXISTS course_modules (
    id integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    course_id varchar(64) NOT NULL,
    title varchar(256) NOT NULL,
    slug varchar(128),
    position integer NOT NULL DEFAULT(0),
    public boolean NOT NULL DEFAULT(0),
    date_created datetime NOT NULL DEFAULT(datetime('now')),
    date_updated datetime,
    FOREIGN KEY (course_id) REFERENCES courses(id)
);

CREATE TABLE IF NOT EXISTS course_lessons (
    id integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    module_id integer NOT NULL,
    title varchar(256) NOT NULL,
    slug varchar(128),
    content_md text NOT NULL DEFAULT(''),
    content_html text NOT NULL DEFAULT(''),
    position integer NOT NULL DEFAULT(0),
    public boolean NOT NULL DEFAULT(0),
    date_created datetime NOT NULL DEFAULT(datetime('now')),
    date_updated datetime,
    FOREIGN KEY (module_id) REFERENCES course_modules(id)
);

CREATE TABLE IF NOT EXISTS course_enrollments (
    id integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    course_id varchar(64) NOT NULL,
    user_id integer NOT NULL,
    status varchar(32) NOT NULL DEFAULT('active'),
    date_enrolled datetime NOT NULL DEFAULT(datetime('now')),
    FOREIGN KEY (course_id) REFERENCES courses(id),
    FOREIGN KEY (user_id) REFERENCES users(id),
    UNIQUE (course_id, user_id)
);

CREATE TABLE IF NOT EXISTS course_progress (
    id integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    course_id varchar(64) NOT NULL,
    module_id integer,
    lesson_id integer,
    user_id integer NOT NULL,
    status varchar(32) NOT NULL DEFAULT('not_started'),
    progress_percent integer NOT NULL DEFAULT(0),
    last_viewed datetime,
    updated_at datetime NOT NULL DEFAULT(datetime('now')),
    FOREIGN KEY (course_id) REFERENCES courses(id),
    FOREIGN KEY (module_id) REFERENCES course_modules(id),
    FOREIGN KEY (lesson_id) REFERENCES course_lessons(id),
    FOREIGN KEY (user_id) REFERENCES users(id)
);

CREATE TABLE IF NOT EXISTS course_resources (
    id integer PRIMARY KEY AUTOINCREMENT NOT NULL,
    lesson_id integer NOT NULL,
    name varchar(256) NOT NULL,
    resource_type varchar(64) NOT NULL DEFAULT('link'),
    url text,
    position integer NOT NULL DEFAULT(0),
    public boolean NOT NULL DEFAULT(1),
    date_created datetime NOT NULL DEFAULT(datetime('now')),
    FOREIGN KEY (lesson_id) REFERENCES course_lessons(id)
);

CREATE INDEX IF NOT EXISTS idx_courses_public ON courses(public);
CREATE INDEX IF NOT EXISTS idx_courses_slug ON courses(slug);
CREATE INDEX IF NOT EXISTS idx_course_modules_slug ON course_modules(slug);
CREATE INDEX IF NOT EXISTS idx_course_lessons_slug ON course_lessons(slug);
CREATE INDEX IF NOT EXISTS idx_course_progress_user_course ON course_progress(user_id, course_id);
CREATE INDEX IF NOT EXISTS idx_course_progress_user_lesson ON course_progress(user_id, lesson_id);
