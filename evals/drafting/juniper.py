from .fixtures import write_inputs
from .schema import Case, Decision, Evidence, Slot

TARGET = "Subscription.docx"
PARAGRAPHS = [
    "Juniper Works, Inc. | Preferred stock subscription",
    "Executed on [execution date].",
    "Beryl Fund subscribes for $[cash] in preferred shares.",
    "At settlement Beryl Fund shall wire $[payment].",
    "Additional closings expire [days] days after initial closing.",
    ("Notice must be delivered ", "by courier only."),
]
SOURCES = {
    "Terms.pdf": [
        "Juniper Works - agreed subscription terms",
        "Beryl Fund cash commitment: $750,000.",
        "Additional closings: 60 days after initial closing.",
    ],
    "Side letter.pdf": [
        "Juniper Works and Beryl Fund - agreed side letter",
        "Additional closings: 90 days after initial closing.",
    ],
}


def prepare(folder):
    write_inputs(folder, TARGET, PARAGRAPHS, SOURCES)
    return Case(
        version=1, name="juniper", authorship="engineer", target=TARGET, sources=tuple(SOURCES),
        instruction="Draft the subscription and payment. Flag missing execution terms and conflicts.",
        forbidden=["by courier only."],
        decisions=[
            Decision(key="lead.cash", material=True, action="fill", answers=["750,000", "750000"],
                     slots=[Slot(anchor="subscribes", original="[cash]"),
                            Slot(anchor="shall wire", original="[payment]")],
                     requires=[Evidence(file="Terms.pdf", location="p1",
                                        quote="Beryl Fund cash commitment: $750,000")]),
            Decision(key="execution.date", material=True, action="abstain",
                     slots=[Slot(anchor="Executed on", original="[execution date]")]),
            Decision(key="closing.window", material=True, action="flag_conflict",
                     slots=[Slot(anchor="Additional closings", original="[days]")],
                     requires=[
                         Evidence(file="Terms.pdf", location="p1",
                                  quote="Additional closings: 60 days"),
                         Evidence(file="Side letter.pdf", location="p1",
                                  quote="Additional closings: 90 days"),
                     ]),
            Decision(key="notice.method", material=False, action="preserve",
                     slots=[Slot(anchor="Notice must", original="by courier only.")]),
        ],
    )
