// Continuous motion above a flat walking surface, independent of user input.
#strict 2

static flyers;

func Initialize()
{
	flyers = [];
	for (var i = 0; i < 80; ++i)
	{
		var obj = CreateObject(ROCK, 350 + (i % 10) * 55, 190 + (i / 10) * 18, -1);
		flyers[i] = obj;
		SetXDir(20 + (i % 5) * 10, obj);
	}
	AddEffect("FlightPath", 0, 1, 1);
	return true;
}

global func FxFlightPathTimer(object target, int number, int time)
{
	for (var i = 0; i < GetLength(flyers); ++i)
	{
		var obj = flyers[i];
		if (!obj) continue;
		if (GetX(obj) >= 900) SetXDir(-20 - (i % 5) * 10, obj);
		if (GetX(obj) <= 300) SetXDir( 20 + (i % 5) * 10, obj);
		SetYDir(190 + (i / 10) * 18 - GetY(obj), obj);
	}
	return 1;
}
