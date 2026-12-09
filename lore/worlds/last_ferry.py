"""Built-in world template: 'Последний паром' (The Last Ferry)."""

from typing import Any

from lore.models import Action
from lore.worlds.base import WorldTemplate


class LastFerryWorld(WorldTemplate):
    """Rules and initial content for the first playable world."""

    id = "last_ferry"
    name = "Последний паром"
    version = 1
    intro = (
        "До прилива остался один рейс. *У печи Мара перебирает медные марки. "
        "Заметив клеймо на ножнах путника, она откладывает счёты.* "
        "«Этот клинок носил мой отец. Где вы его нашли?»"
    )
    places = {
        "inn": "Таверна «У отлива»",
        "pier": "Старая пристань",
        "island": "Остров маяка",
    }
    transitions = {
        "inn": ["pier"],
        "pier": ["inn", "island"],
        "island": ["pier"],
    }
    cast = {
        "mara": ("Мара", "inn"),
        "lev": ("Лев", "pier"),
    }
    default_cards = {
        "player": (
            "Путник со старым клинком, который хочет попасть на остров маяка.",
            "",
        ),
        "mara": (
            "Хозяйка таверны, у которой паромщик оставляет марки для пассажиров.",
            "Говорит негромко и прямо, редко задаёт второй вопрос.",
        ),
        "lev": (
            "Паромщик, который знает каждую отмель у старой пристани.",
            "Короткие фразы. О приливе говорит точнее, чем о времени.",
        ),
    }
    default_card_extras = {
        "mara": {
            "goals": "Вернуть отцовский клинок.",
            "principles": "Держит слово. Оценивает клинок по клейму.",
        },
        "lev": {
            "goals": "Перевезти пассажиров и сохранить паром до прилива.",
            "principles": "Проверяет марку или свидетельство. Слова путника сами по себе не доказательство.",
        },
    }
    offscreen_events = (("beacon_watch", 5, "pier"),)

    def resolve_offscreen(self, event: str, state: dict[str, Any]) -> tuple[str, str]:
        if event != "beacon_watch":
            return super().resolve_offscreen(event, state)
        if state["minutes"] >= 30:
            return (
                "Смотритель зажёг резервный фонарь после долгого ремонта.",
                "Со стороны острова вместо широкого луча виден один слабый огонёк.",
            )
        return (
            "Смотритель закончил проверку маяка и подал сигнал парому.",
            "На воде дважды вспыхивает луч маяка.",
        )
    default_items = {
        "sword": "Клинок смотрителя",
        "token": "Паромная марка",
    }
    default_relationships = [
        {
            "source": "mara",
            "target": "player",
            "label": "Хочет вернуть клинок отца",
        },
        {
            "source": "lev",
            "target": "mara",
            "label": "Оставляет марки для пассажиров",
        },
    ]

    def initial_state(self) -> dict[str, Any]:
        return {
            "place": "inn",
            "owners": {"sword": "player", "token": "mara"},
            "minutes": 0,
        }

    def perform(self, state: dict[str, Any], action: Action) -> str:
        if action == Action(kind="narrative", target="", item=""):
            return "Свободная сцена. Положение персонажей и предметов сохраняется."
        if action not in self.choices(state).values():
            raise ValueError("Это действие недоступно в текущей сцене.")
        if action.kind == "move":
            if action.target == "island" and state["owners"].get("token") != "lev":
                raise ValueError(
                    "Лев придерживает сходни. Для переправы отдайте ему паромную марку."
                )
            state["place"] = action.target
            return {
                "inn": "*Путник возвращается к теплу печи.*",
                "pier": "На пристани Лев выбирает слабину каната. Паром ещё здесь.",
                "island": (
                    "Киль касается гальки. Наверху загорается маяк. "
                    "Путник успел на последний паром."
                ),
            }[action.target]
        if action.kind == "give":
            state["owners"][action.item] = action.target
            if (
                action.target == "mara"
                and action.item == "sword"
                and state["owners"].get("token") == "mara"
            ):
                state["owners"]["token"] = "player"
                return (
                    "*Мара узнаёт отцовское клеймо и принимает клинок. "
                    "Она вкладывает путнику в ладонь паромную марку.* "
                    "«Отдай Льву, он перевезёт»."
                )
            return f"*{self.cast[action.target][0]} принимает предмет «{self.item_name(state, action.item)}».*"
        if action.kind == "drop":
            state["owners"][action.item] = state["place"]
            return f"*Путник кладёт предмет «{self.item_name(state, action.item)}».*"
        if action.kind == "take":
            state["owners"][action.item] = "player"
            return f"*Путник подбирает предмет «{self.item_name(state, action.item)}».*"
        if action.kind == "talk":
            if action.target == "lev":
                return (
                    "«Можно отчаливать», — говорит Лев."
                    if state["owners"].get("token") == "lev"
                    else "«Марку, пожалуйста. Билеты сегодня у Мары», — говорит Лев."
                )
            if action.target == "mara":
                return (
                    "«Береги себя на переправе», — говорит Мара."
                    if state["owners"].get("sword") == "mara"
                    else "«Верни отцовский клинок, и я оплачу тебе переправу», — говорит Мара."
                )
            return f"*{self.cast[action.target][0]} внимательно слушает.*"
        return {
            "inn": "За запотевшим окном видны огни пристани. У печи сидит Мара.",
            "pier": "На воде качается паром. Лев ждёт у сходней.",
            "island": "Луч маяка проходит над крышами спящего порта.",
        }[state["place"]]


LAST_FERRY = LastFerryWorld()
