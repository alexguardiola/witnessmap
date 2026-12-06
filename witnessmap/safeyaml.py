"""YAML loading for files someone else may have written.

`yaml.safe_load` builds nested aliases as shared objects, so loading `a9: [*a8, *a8, ...]` is cheap; the cost comes
later, when a collector walks the value and visits every copy. Nine levels of nine take seconds, twelve take hours.
The check here counts the values the way a walk would meet them and stops at a limit no honest file comes near.
"""
import yaml

MAX_VALUES = 1_000_000


class YamlTooLargeError(yaml.YAMLError):
    def __str__(self) -> str:
        return f"the document expands to more than {MAX_VALUES} values (nested aliases?)"


def _bounded(doc):
    seen, stack = 0, [doc]
    while stack:
        value = stack.pop()
        seen += 1
        if seen > MAX_VALUES:
            raise YamlTooLargeError()
        if isinstance(value, dict):
            children = [*value.keys(), *value.values()]
        elif isinstance(value, (list, tuple, set, frozenset)):
            children = value
        else:
            continue
        # Every queued value is counted when it is popped, so a queue past the limit is refused now: a list of
        # thousands of aliases to itself would otherwise fill memory long before the count gets there.
        if seen + len(stack) + len(children) > MAX_VALUES:
            raise YamlTooLargeError()
        stack.extend(children)
    return doc


def load(text: str):
    return _bounded(yaml.safe_load(text))


def load_all(text: str) -> list:
    """Each document of the stream gets its own limit: a rendered bundle of many manifests is not one large file."""
    return [_bounded(doc) for doc in yaml.safe_load_all(text)]
