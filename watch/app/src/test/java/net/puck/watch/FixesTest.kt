package net.puck.watch

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Test

class FixesTest {
    private val sign = { n: String, i: String, d: String -> "signed:$n:$i:$d" }
    private fun list(vararg ids: String, nonce: String = "0123456789abcdef0123456789abcdef") =
        JSONObject().put("type", "fixes").put("nonce", nonce).put("fixes", JSONArray().apply {
        ids.forEach { put(JSONObject().put("id", it).put("heard", "where are you running").put("does", "say where I run")
            .put("changed", "1 line of commands.py").put("checked", "all 2,300 of my tests pass with it")) }
    })
    private fun answer(id: String, state: String, said: String) =
        JSONObject().put("type", "fix").put("id", id).put("state", state).put("said", said)

    @Test fun `what waits stays shown after the connection, but is decided only with a list sent over a live one`() {
        val f = Fixes()
        f.shown(list("a", "b"))
        assertEquals(listOf("a", "b"), f.waiting.value.map { it.id })
        assertEquals("say where I run", f.waiting.value[0].does)
        f.lost()   // the conversation ended: "A fix is waiting" stays, to be opened again (2026-12-21)
        assertEquals(listOf("a", "b"), f.waiting.value.map { it.id })
        assertNull(f.decide("a", approve = true, sign = sign))   // ...but its nonce went with the connection
        assertEquals(Fixes.LIST_AGAIN, f.whyNot())
        f.shown(list("b", nonce = "fedcba9876543210fedcba9876543210"))   // the next connection's server: what waits now
        assertEquals(listOf("b"), f.waiting.value.map { it.id })
        assertEquals("fix", f.decide("b", approve = true, sign = sign)!!.getString("type"))
        f.reset()
        assertEquals(emptyList<Fixes.Fix>(), f.waiting.value)
    }

    @Test fun `Puck asks for the fix to be opened, and says when one it put in is in`() {
        val f = Fixes()
        f.shown(list("a"))
        assertEquals(false, f.openWanted.value)
        f.shown(list("a").put("open", true))
        assertEquals(true, f.openWanted.value)
        f.lost()   // (quieted, or the conversation went first: not opened after all)
        assertEquals(false, f.openWanted.value)
        f.shown(JSONObject().put("type", "fixes").put("nonce", "0123456789abcdef0123456789abcdef").put("open", true)
            .put("fixes", JSONArray()))
        assertEquals(false, f.openWanted.value)   // (nothing to open)
        f.shown(list("a"))
        f.decide("a", approve = true, sign = sign)
        f.heard(answer("a", "shipping", "Putting the fix in: back in a few seconds."))
        assertEquals("a", f.goingIn)
        f.heard(answer("b", "in", "The fix is in: I understand \u201cx\u201d now."))
        assertEquals("a", f.goingIn)   // (another one's)
        f.heard(answer("a", "in", "The fix is in: I understand \u201cwhere are you running\u201d now."))
        assertNull(f.goingIn)
        assertEquals("The fix is in: I understand \u201cwhere are you running\u201d now.", f.answer.value)
    }

    @Test fun `a server that sends no list after its hello leaves nothing waiting here`() {
        val f = Fixes()
        f.shown(list("a"))
        f.hello()
        assertTrue(f.unlisted())
        assertEquals(listOf("a"), f.waiting.value.map { it.id })   // (until it has had its time: PuckClient)
        f.shown(list("a"))
        assertEquals(false, f.unlisted())
    }

    @Test fun `a look back ends only its own fix`() {
        val f = Fixes()
        f.shown(list("a", "b"))
        f.heard(answer("a", "shipping", "Putting the fix in."))
        f.heard(answer("b", "shipping", "Putting the fix in."))
        f.noLongerGoingIn("a")
        assertEquals("b", f.goingIn)
        f.noLongerGoingIn("b")
        assertNull(f.goingIn)
    }

    @Test fun `a long message stays up long enough to read, a short one as before`() {
        assertEquals(2500L, flashMs("Quiet"))
        assertTrue(flashMs("The fix is in: I understand \u201cWhich language model powers you?\u201d now.") in 3500L..7000L)
        assertEquals(7000L, flashMs("x".repeat(500)))
    }

    @Test fun `a yes on its way when the connection went - the buttons come back`() {
        val f = Fixes()
        f.shown(list("a"))
        f.decide("a", approve = true, sign = sign)
        assertEquals("a", f.sending.value)
        f.lost()
        assertNull(f.sending.value)
        f.unreachable("Can't reach Puck's server.")
        assertEquals("Can't reach Puck's server.", f.answer.value)
        assertEquals(1, f.answered.value)
    }

    @Test fun `a tap is sent once, and the fix leaves only when Puck says it is shipping or declined`() {
        val f = Fixes()
        f.shown(list("a", "b"))
        val sent = f.decide("a", approve = true, now = 1000, sign = sign)!!
        assertEquals(listOf("fix", "a", "approve"), listOf(sent.getString("type"), sent.getString("id"), sent.getString("decision")))
        assertEquals("signed:0123456789abcdef0123456789abcdef:a:approve", sent.getString("proof"))
        assertEquals("a", f.sending.value)
        assertNull(f.decide("b", approve = false, now = 2000, sign = sign))   // (the last one is still unanswered)
        assertEquals(listOf("a", "b"), f.waiting.value.map { it.id })
        f.heard(answer("a", "shipping", "Putting the fix in."))
        assertEquals(listOf("b"), f.waiting.value.map { it.id })
        assertNull(f.sending.value)
        assertEquals("Putting the fix in.", f.answer.value)
    }

    @Test fun `a refusal keeps the fix, with Puck's reason`() {
        val f = Fixes()
        f.shown(list("a"))
        f.decide("a", approve = true, now = 0, sign = sign)
        f.heard(answer("a", "refused", "I'm standing down, so I won't change my own code."))
        assertEquals(listOf("a"), f.waiting.value.map { it.id })
        assertEquals("I'm standing down, so I won't change my own code.", f.answer.value)
    }

    @Test fun `no answer gives the buttons back and says so, and a fix not shown can't be decided`() {
        val f = Fixes()
        f.shown(list("a"))
        f.decide("a", approve = false, now = 0, sign = sign)
        f.unanswered(now = Fixes.ANSWER_MS - 1)
        assertEquals("a", f.sending.value)
        f.unanswered(now = Fixes.ANSWER_MS)
        assertNull(f.sending.value)
        assertEquals("No answer from Puck. Try again.", f.answer.value)
        assertNull(f.decide("zz", approve = true, now = Fixes.ANSWER_MS + 1, sign = sign))
        assertNull(f.decide("a", approve = true, now = Fixes.ANSWER_MS + 2, sign = sign))   // (its nonce is used: a new list first)
        f.shown(list("a", nonce = "fedcba9876543210fedcba9876543210"))
        assertEquals("fedcba9876543210fedcba9876543210", f.decide("a", approve = true, now = Fixes.ANSWER_MS + 3, sign = sign)!!.getString("nonce"))
    }

    @Test fun `no list from this connection's server, nothing to sign, nothing sent`() {
        val f = Fixes()
        f.shown(list("a", nonce = ""))
        assertNull(f.decide("a", approve = true, now = 0, sign = sign))
    }

    @Test fun `why a tap can't go, and the same answer twice is shown twice`() {
        val f = Fixes()
        assertEquals(Fixes.LIST_AGAIN, f.whyNot())
        f.shown(list("a", "b"))
        assertEquals("", f.whyNot())
        f.decide("a", approve = false, now = 0, sign = sign)
        assertEquals("Still waiting for Puck's answer.", f.whyNot(now = 1))
        f.heard(answer("a", "refused", "Set aside."))
        f.heard(answer("b", "refused", "Set aside."))
        assertEquals(2, f.answered.value)
    }

    @Test fun `what the server sends is bounded`() {
        val many = list(*Array(12) { "f$it" })
        many.getJSONArray("fixes").put(JSONObject().put("heard", "no id"))
        assertEquals(Fixes.MOST, Fixes.parse(many).size)
        assertEquals(0, Fixes.parse(list("x".repeat(41))).size)
        assertEquals(0, Fixes.parse(JSONObject().put("type", "fixes")).size)
    }
}
