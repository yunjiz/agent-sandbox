package gouuid

import "github.com/google/uuid"

// Valid tells whether the text is a UUID.
func Valid(text string) bool { return uuid.Validate(text) == nil }
