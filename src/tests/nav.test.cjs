const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = fs.readFileSync(process.env.NAV_SCRIPT ||
    path.join(__dirname, "../assets/js/nav.js"), "utf8");

function element(text = "", active = false) {
    const classes = new Set(active ? ["active"] : []);
    const attributes = new Map(active ? [["aria-current", "page"]] : []);
    return {
        textContent: text,
        classList: {
            contains: name => classes.has(name),
            add: name => classes.add(name),
            toggle(name, enabled) {
                if (enabled) classes.add(name); else classes.delete(name);
            }
        },
        getAttribute: name => attributes.get(name),
        setAttribute: (name, value) => attributes.set(name, value),
        removeAttribute: name => attributes.delete(name)
    };
}

function run(label, links, outsideMatch = null) {
    const navbar = label === null ? null : {
        getAttribute: () => label,
        querySelectorAll: () => links
    };
    const document = {
        cookie: "", body: element(), documentElement: element(),
        getElementById: () => navbar,
        querySelectorAll: () => [],
        evaluate: () => ({singleNodeValue: outsideMatch ||
            links.find(link => link.textContent === label) || null})
    };
    vm.runInNewContext(script, {document, XPathResult: {FIRST_ORDERED_NODE_TYPE: 1}});
}

test("only the selected navbar link is current, even when body text matches", () => {
    const links = [element("Home"), element("Practice"), element("Contests", true)];
    const outside = element("Practice");
    run("Practice", links, outside);
    assert.deepEqual(links.map(link => link.classList.contains("active")), [false, true, false]);
    assert.equal(links[1].getAttribute("aria-current"), "page");
    assert.equal(outside.classList.contains("active"), false);
});

test("unknown sections clear stale selection", () => {
    const links = [element("Home", true), element("Practice", true)];
    run("Unknown", links);
    for (const link of links) {
        assert.equal(link.classList.contains("active"), false);
        assert.equal(link.getAttribute("aria-current"), undefined);
    }
});

test("selection tolerates whitespace and nested label text", () => {
    const links = [element(" Home "), element(" Practice ")];
    run("  Practice  ", links);
    assert.equal(links[1].getAttribute("aria-current"), "page");
});

test("duplicate labels still produce only one current link", () => {
    const links = [element("Practice", true), element("Practice", true)];
    run("Practice", links);
    assert.deepEqual(links.map(link => link.classList.contains("active")), [true, false]);
});

test("pages without a navbar remain valid", () => {
    assert.doesNotThrow(() => run(null, []));
});
