"""What the operator is told when something cannot be done."""


class JobProblem(Exception):
    """A request that cannot be done. The message is written for the operator."""
