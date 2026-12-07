"""Rule violations carry a stable code and a fixed, input-free message."""


class MechanicsError(ValueError):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
