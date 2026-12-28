"""Texts for the user that can be shown in another language later."""


class Text(str):
    """An English sentence that remembers its template and values, so that the admin page can translate it."""

    template: str
    values: dict

    def __new__(cls, template: str, **values):
        text = super().__new__(cls, template.format(**values) if values else template)
        text.template = template
        text.values = values
        return text


def message_of(error: Exception) -> str:
    """The text of an error. Unlike str(error) it keeps the template of a Text."""
    if error.args and isinstance(error.args[0], str) and error.args[0]:
        return error.args[0]
    return str(error) or type(error).__name__
