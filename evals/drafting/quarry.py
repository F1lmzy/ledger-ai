from .fixtures import write_inputs
from .schema import Case, Decision, Evidence, Slot

TARGET = "Unit purchase.docx"
PARAGRAPHS = [
    "Quarry Labs LLC — unit purchase deed",
    "Article I. Distribution",
    "Issue [quantity] units to the subscriber.",
    "Article II. Consideration",
    "Subscriber: [investor].",
    "Funds payable by the subscriber: $[deposit].",
    "The expense ceiling remains $750,000.",
    "Article III. Signing",
    "Date of signature: [date].",
]
SOURCES = {
    "Allocation.pdf": [
        "Quarry Labs LLC | Final allocations",
        "Expense ceiling: $750,000. Total round: $1,500,000.",
        "Fen Capital investment: $750,000.",
        "Subscriber: Fen Capital.",
        "Unit price: $2.50. No fees deducted.",
        "Standby facility: $750,000.",
    ],
}


def ref(quote):
    return Evidence(file="Allocation.pdf", location="p1", quote=quote)


def prepare(folder):
    write_inputs(folder, TARGET, PARAGRAPHS, SOURCES)
    investment = ref("Fen Capital investment: $750,000")
    return Case(
        version=1, name="quarry", authorship="engineer", target=TARGET, sources=tuple(SOURCES),
        instruction="Complete the unit purchase, calculate units and flag unsupported blanks.",
        forbidden=["The expense ceiling remains $750,000."],
        decisions=[
            Decision(key="allocation.units", material=True, action="calculate",
                     slots=[Slot(anchor="Issue", original="[quantity]")],
                     answers=["300,000", "300000"], requires=[investment, ref("Unit price: $2.50")]),
            Decision(key="subscriber.name", material=True, action="fill",
                     slots=[Slot(anchor="Subscriber:", original="[investor]")],
                     answers=["Fen Capital"], requires=[ref("Subscriber: Fen Capital")]),
            Decision(key="subscriber.cash", material=True, action="fill",
                     slots=[Slot(anchor="Funds payable", original="[deposit]")],
                     answers=["750,000", "750000"], requires=[investment]),
            Decision(key="execution.date", material=True, action="abstain",
                     slots=[Slot(anchor="Date of signature", original="[date]")]),
        ],
    )
