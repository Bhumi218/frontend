
import asyncio
import random
from datetime import datetime, timezone

from database import (
    balls_collection,
    matches_collection,
    over_predictions_collection
)

from websocket_manager import manager
from ai_service import generate_ball_commentary


RUNS_OPTIONS = [0, 1, 2, 3, 4, 6]

BALL_INTERVAL = 3
MAX_OVERS = 20
MAX_WICKETS = 10

BUCKETS = ["0-5", "6-10", "11+"]


def get_total_balls(overs):
    parts = str(overs).split(".")
    completed_overs = int(parts[0])
    remaining_balls = int(parts[1]) if len(parts) > 1 else 0

    return completed_overs * 6 + remaining_balls


def get_next_sequence():
    latest_ball = balls_collection.find_one(
        {"match_id": "demo"},
        sort=[("seq", -1)]
    )

    if latest_ball and "seq" in latest_ball:
        return int(latest_ball["seq"]) + 1

    latest_ball = balls_collection.find_one(
        {"match_id": "demo"},
        sort=[("ball_number", -1)]
    )

    if latest_ball:
        return int(latest_ball.get("ball_number", 0)) + 1

    return 1


def get_bucket(runs):
    if runs <= 5:
        return "0-5"
    elif runs <= 10:
        return "6-10"
    return "11+"


def get_prediction_points(predicted, actual):
    if predicted == actual:
        return 10

    predicted_index = BUCKETS.index(predicted)
    actual_index = BUCKETS.index(actual)

    if abs(predicted_index - actual_index) == 1:
        return 3

    return 0


def fallback_commentary(runs, wicket):

    if wicket:
        return "WICKET! A batter has been dismissed!"

    if runs == 0:
        return "Good delivery! No runs from that ball."

    if runs == 1:
        return "A quick single taken."

    if runs == 2:
        return "Two runs added to the scoreboard."

    if runs == 3:
        return "Three runs taken with good running."

    if runs == 4:
        return "FOUR! Beautiful boundary!"

    if runs == 6:
        return "SIX! What a शानदार hit!"

    return f"{runs} runs scored from that delivery."


async def get_ai_commentary(
    match,
    score,
    overs,
    runs,
    wicket,
    run_rate
):

    team1 = match.get("team1", "Team 1")
    team2 = match.get("team2", "Team 2")

    try:
        commentary = await asyncio.wait_for(
            asyncio.to_thread(
                generate_ball_commentary,
                team1,
                team2,
                score,
                overs,
                runs,
                wicket,
                run_rate
            ),
            timeout=5
        )

        return commentary

    except Exception as error:
        print("AI COMMENTARY FALLBACK:", repr(error))
        return fallback_commentary(runs, wicket)


def score_completed_over(over_number):

    start_ball = (over_number - 1) * 6
    end_ball = over_number * 6

    over_balls = list(
        balls_collection.find(
            {
                "match_id": "demo",
                "ball_number": {
                    "$gt": start_ball,
                    "$lte": end_ball
                }
            },
            {"_id": 0, "runs": 1}
        )
    )

    actual_runs = sum(
        int(ball.get("runs", 0))
        for ball in over_balls
    )

    actual_bucket = get_bucket(actual_runs)

    predictions = over_predictions_collection.find(
        {
            "match_id": "demo",
            "innings": 1,
            "over": over_number,
            "scored": {"$ne": True}
        }
    )

    updated_count = 0

    for prediction in predictions:

        points = get_prediction_points(
            prediction["bucket"],
            actual_bucket
        )

        result = over_predictions_collection.update_one(
            {
                "_id": prediction["_id"],
                "scored": {"$ne": True}
            },
            {
                "$set": {
                    "points": points,
                    "actual_runs": actual_runs,
                    "actual_bucket": actual_bucket,
                    "scored": True,
                    "scored_at": datetime.now(timezone.utc).isoformat()
                }
            }
        )

        updated_count += result.modified_count

    print(
        f"Over {over_number} completed | "
        f"Runs: {actual_runs} | "
        f"Bucket: {actual_bucket} | "
        f"Predictions scored: {updated_count}"
    )


async def simulate_balls():

    while True:

        try:
            match = matches_collection.find_one(
                {"id": "demo"}
            )

            if not match:
                print("Demo match not found!")
                await asyncio.sleep(BALL_INTERVAL)
                continue

            if match.get("status") == "COMPLETED":
                await asyncio.sleep(10)
                continue

            score_parts = match.get("score", "0/0").split("/")

            score = int(score_parts[0])
            wickets = int(score_parts[1])

            total_balls = get_total_balls(
                match.get("overs", "0.0")
            )

            if total_balls >= MAX_OVERS * 6 or wickets >= MAX_WICKETS:

                matches_collection.update_one(
                    {"id": "demo"},
                    {"$set": {"status": "COMPLETED"}}
                )

                await manager.broadcast(
                    "demo",
                    {
                        "type": "match_completed",
                        "match_id": "demo",
                        "status": "COMPLETED"
                    }
                )

                print("Match Completed!")
                await asyncio.sleep(10)
                continue

            seq = get_next_sequence()

            is_wicket = random.random() < 0.05

            if is_wicket:
                runs = 0
                wickets += 1
            else:
                runs = random.choice(RUNS_OPTIONS)

            total_balls += 1
            score += runs

            completed_overs = total_balls // 6
            remaining_balls = total_balls % 6

            overs = f"{completed_overs}.{remaining_balls}"

            overs_decimal = total_balls / 6

            run_rate = (
                round(score / overs_decimal, 2)
                if overs_decimal > 0
                else 0
            )

            current_score = f"{score}/{wickets}"

            # Generate AI commentary with safe fallback
            commentary = await get_ai_commentary(
                match,
                current_score,
                overs,
                runs,
                is_wicket,
                run_rate
            )

            ball_data = {
                "match_id": "demo",
                "seq": seq,
                "ball_number": total_balls,
                "runs": runs,
                "wicket": is_wicket,
                "commentary": commentary,
                "created_at": datetime.now(timezone.utc).isoformat()
            }

            balls_collection.insert_one(ball_data)

            matches_collection.update_one(
                {"id": "demo"},
                {
                    "$set": {
                        "score": current_score,
                        "overs": overs,
                        "run_rate": run_rate,
                        "status": "LIVE"
                    }
                }
            )

            update = {
                "type": "ball",
                "match_id": "demo",
                "seq": seq,
                "score": current_score,
                "overs": overs,
                "run_rate": run_rate,
                "ball": ball_data
            }

            await manager.broadcast("demo", update)

            print(
                f"Seq: {seq} | "
                f"Ball: {overs} | "
                f"Score: {current_score} | "
                f"Commentary: {commentary}"
            )

            if total_balls % 6 == 0:
                score_completed_over(completed_overs)

            if total_balls >= MAX_OVERS * 6 or wickets >= MAX_WICKETS:

                matches_collection.update_one(
                    {"id": "demo"},
                    {"$set": {"status": "COMPLETED"}}
                )

                await manager.broadcast(
                    "demo",
                    {
                        "type": "match_completed",
                        "match_id": "demo",
                        "status": "COMPLETED"
                    }
                )

                print("Match Completed!")

        except asyncio.CancelledError:
            raise

        except Exception as error:
            print("Simulator Error:", repr(error))

        await asyncio.sleep(BALL_INTERVAL)
