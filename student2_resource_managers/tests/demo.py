"""Manual demo environment. No requests go to the persistent services."""
from rm_server import server
from rm_support import isolated_rm


if __name__ == "__main__":
    with isolated_rm() as airline, isolated_rm("hotel") as hotel:
        with server(airline) as a, server(hotel) as h:
            print("Temporary RMs. Copy these two lines to PowerShell:")
            print(f"$air = '{a}'")
            print(f"$hotel = '{h}'")
            input("Press Enter to stop both temporary RMs and discard the demo data. ")
