from data_acquisition.shared.errors import PlatformError


class InvalidEmailConfiguration(PlatformError):
    code = "invalid_email_configuration"


class MissingSmtpCredential(PlatformError):
    code = "missing_smtp_credential"


class InvalidAlarmConfiguration(PlatformError):
    code = "invalid_alarm_configuration"


class InvalidAlarmState(PlatformError):
    code = "invalid_alarm_state"
