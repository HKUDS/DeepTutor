"""Original practice material shared as immutable source text across workspaces."""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .storage import LanguageReadingStore

EXAMPLE_ID = "english-reading-example"
EXAMPLE_TITLE = "Small changes in everyday places"
EXAMPLE_ARTICLES = (
    (
        "The library that lends a little quiet",
        """On the first Tuesday of every month, the library in Bell Street used to stay open late for a book club. People brought biscuits, argued about endings and sometimes forgot the name of the author altogether. Then the heating in the meeting room broke. While the group waited for repairs, the librarian, Ada Morris, put a handwritten sign on a table upstairs. It invited anyone who wanted a quiet hour to come and read beside her.

Only three people came the first evening. One read a detective novel. Another worked slowly through the instructions for a sewing machine she had bought secondhand. The third, a delivery driver called Neil, opened a newspaper and fell asleep. When he woke up, he offered to leave. Ada found him a cushion and turned another page of her book.

By the time the heating was fixed, the upstairs table was full most Tuesdays. Ada asked the readers whether they wanted to join the book club downstairs. A few did. Most wanted to keep the table. A student explained that reading alone at home felt like one more assignment waiting to be finished. Upstairs, with other people turning pages, she could put a difficult book down for a moment without reaching for her phone.

The library kept both evenings going. There was one small disagreement about a clock above the table. Its ticking bothered a few readers, but Neil relied on it to catch his bus. In the end, Ada moved the clock into the hall, where anyone could check the time on the way to fill a water bottle.

Ada sometimes gets letters from other librarians asking for a list of books to buy or rules to put on the door. She sends them a photograph of the table instead. The chairs do not match, and one leg rests on a folded piece of cardboard. What she hopes they will notice is the empty chair at the far end. Even on a busy night, somebody always makes room for one more.""",
    ),
    (
        "What the tide left on the steps",
        """Every morning on her way to the bakery, Mina crossed a flight of stone steps leading down to the harbour. She could tell how high the water had risen in the night by the dark line it left behind. One dry morning in April, the line reached the fourth step. Yet a brass plate fixed there by the harbour office said the water had never climbed that high in spring.

Mina took a photograph. Over the next fortnight she took another each morning, standing in the same doorway so that the edges of the steps lined up. Her brother looked at the pictures and suggested a simple explanation. A passing boat might throw water up the steps, wetting the stone above the actual tide. Mina liked the idea because it gave her something she could check. On Sunday, when the bakery opened late, she sat on the steps with a flask and a notebook.

The first fishing boat sent a thin sheet of water over her shoes. It dried in less than ten minutes. The line she had photographed stayed dark until noon. As she watched it, a gardener from the house above the harbour leaned over his gate and emptied a watering can into a planter. Water trickled from a gap in the wall and spread along the fourth step.

Mina laughed, then crossed out the heading in her notebook. She had called it “Spring tides”. Underneath she wrote “Wet steps” and kept taking photographs. Some mornings the gardener was away, and the stone still carried a dark line. On those days it tended to run the full width of the stairs. The water from the planter usually stopped halfway across.

At the end of May, Mina sent the harbour office a few of her pictures. She included the dates and the times, and marked the mornings when she had seen the gardener. She left the old brass plate out of her letter. Before anybody replaced it, she thought, someone ought to measure the water itself.""",
    ),
)


def ensure_example(store: "LanguageReadingStore") -> None:
    store.insert_document(
        document_id=EXAMPLE_ID,
        title=EXAMPLE_TITLE,
        filename="english-reading-example.txt",
        passages=EXAMPLE_ARTICLES,
        example=True,
    )
