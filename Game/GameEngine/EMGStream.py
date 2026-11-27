class EMGStreamReceiver:
    def __init__(self, *args, **kwargs):
        raise RuntimeError(
            "EMGStreamReceiver was removed from the game engine. "
            "Start Integration.run_game, which wires Bridge.udp_game_bridge to GameAPI."
        )
